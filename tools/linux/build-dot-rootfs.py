#!/usr/bin/env python3
"""Build the Echo Dot's root filesystem tarball: what a Dot running TECHO5 Linux installs into a slot.

    python3 tools/linux/build-dot-rootfs.py --daemon bin/echod-dot --release v0.0.0-test --out build/rootfs.tar.gz

Nothing of any one unit goes in: no firmware (each unit adopts its own into the store), no keys, no Wi-Fi,
no Home Assistant identity, so it can be published. The boot image is not in it: the installer builds that
per unit. Inputs (docs/building.md): the Alpine base, busybox.static, apks-dot/ and apks-bt-dot/ in
TECHO5_INPUTS (default inputs/), and bin/wmtup, bin/btbridge, build/bluealsa/bluealsa, and the
vendor-wake helpers (pryon_stream and vendorwake-exec, built by TECHO5's tools/vendorwake/build.sh
with the Android NDK); bin/techo5-librespot when it is there, and bin/techo5-shairport-sync and
bin/techo5-nqptp (AirPlay 2) when both are.

--board donut builds the Echo Dot 3rd gen's instead: echod built with -tags dot,donut, the Dot 3's boot
scripts (rootfs-donut, over the Dot 2's), our wpa_supplicant (build-wpa-supplicant.sh) in place of
Alpine's, the Bluetooth stack its stock kernel lacks as modules (build-bt-modules.sh), and its own
packages (packages-donut.txt, apks-donut-dot/ in TECHO5_INPUTS: the sign-in hotspot's hostapd); no wmtup.
The Dot 2's and the Dot 3's both carry the hotspot's dnsmasq (packages-hotspot.txt, apks-hotspot-dot/).
The Echo Input (cupcake) is the Dot 3's board and runs this same root filesystem.

--board cannoli builds the Echo Dot 5th gen's: echod built with -tags dot,cannoli, its boot scripts
(rootfs-cannoli, over the Dot 2's), our wpa_supplicant, and the Bluetooth stack for its stock kernel
(build-cannoli-bt-modules.sh, with their load-order) and bin/ubiblock (cmd/ubiblock, through which boot.sh
adopts the unit's speaker tuning from system_a); no wmtup. Its Wi-Fi and Bluetooth driver and
firmware are the unit's own and stay out: the slot-B ramdisk, built from the unit's backup, adopts them
into the store at boot (init-cannoli). bluez-alsa is build-bluealsa.sh's when built, else Alpine's.
--board churro builds the Echo Pop's (MT8519, arm64) for TECHO5's own Linux 6.18 kernel: an aarch64 Alpine
base and packages (fetch-churro-inputs.py, in inputs-churro/), echod built for arm64 with -tags
dot,cannoli,churro, its boot scripts (rootfs-churro, over the Dot 2's) and the MT7663 Wi-Fi/Bluetooth firmware
in /lib/firmware. Every driver is in the kernel, so no modules, no btbridge (hci0 is native), no wmtup, no
ubiblock and no vendor wake helpers; wpa_supplicant and bluez-alsa are Alpine's. No receivers built here
(librespot, shairport-sync, nqptp): AirPlay is Alpine's classic shairport-sync. No ext4 tools (UBIFS only).
Windows, Linux and macOS alike; needs Python 3.
"""
import argparse
import glob
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))


def btbridge_text(path):
    """Which btbridge a build takes: its path, sha256, and whether it knows -legacy-advertising (the
    Echo Dot 5th gen's techo5-bt passes it only to one that does)."""
    with open(path, 'rb') as f:
        data = f.read()
    return '%s (sha256 %s, %s -legacy-advertising)' % (path, hashlib.sha256(data).hexdigest(),
                                                       'with' if b'legacy-advertising' in data else 'without')


def notice_data():
    """mkrootfs.py's arguments that put the repository's NOTICE in the image, at
    /usr/share/licenses/techo5/NOTICE."""
    notice = os.path.join(REPO, 'NOTICE')
    if not os.path.exists(notice):
        sys.exit('no NOTICE at %s: the image carries it' % notice)
    return ['--data', '%s=/usr/share/licenses/techo5/NOTICE' % notice]


# The sandboxed Pryon wake-word helper and its launcher, installed root-owned 0755 for echod.
VENDORWAKE_DESTS = (
    ('pryon_stream', '/usr/local/lib/techo5/pryon_stream'),
    ('vendorwake-exec', '/usr/local/lib/techo5/vendorwake-exec'),
)


def default_techo5(techo5=None):
    """The TECHO5 checkout beside this repository (or TECHO5 in the environment)."""
    return techo5 or os.environ.get('TECHO5') or os.path.join(os.path.dirname(REPO), 'techo5')


def resolve_vendorwake(pryon_stream=None, vendorwake_exec=None, techo5=None, build_missing=True):
    """Find pryon_stream and vendorwake-exec in bin/ or <techo5>/tools/vendorwake/out/, building them
    from <techo5>/tools/vendorwake/build.sh on Linux when neither location has them yet. Explicit
    paths are used as given without running build.sh."""
    j = os.path.join
    t5 = default_techo5(techo5)
    t5_out = j(t5, 'tools', 'vendorwake', 'out')

    def pick(given, name):
        if given is not None:
            return given
        in_bin = j(REPO, 'bin', name)
        if os.path.exists(in_bin):
            return in_bin
        in_t5 = j(t5_out, name)
        if os.path.exists(in_t5):
            return in_t5
        return in_bin

    ps = pick(pryon_stream, 'pryon_stream')
    ve = pick(vendorwake_exec, 'vendorwake-exec')
    need_build = ((pryon_stream is None and not os.path.exists(ps)) or
                  (vendorwake_exec is None and not os.path.exists(ve)))
    if need_build and build_missing and sys.platform.startswith('linux'):
        build_sh = j(t5, 'tools', 'vendorwake', 'build.sh')
        if os.path.exists(build_sh):
            rc = subprocess.run(['bash', build_sh]).returncode
            if rc != 0:
                sys.exit('building vendor-wake helpers failed (%s): Android NDK is required '
                         '(set NDK=/path/to/ndk)' % build_sh)
            if pryon_stream is None:
                ps = j(t5_out, 'pryon_stream')
            if vendorwake_exec is None:
                ve = j(t5_out, 'vendorwake-exec')
    return ps, ve


# The setup page's reader (TECHO5 cmd/vendorwake-wasm and Go's loader for it), served from beside the
# helpers: a Fire OS file is read on the owner's computer instead of the Dot (0644).
VENDORWAKE_READER = ('vendorwake.wasm.gz', 'wasm_exec.js')


def vendorwake_reader_data(pryon_stream):
    """mkrootfs.py --data arguments for the setup page's reader, from beside pryon_stream (build.sh
    writes them there). A build without them still works: the page reads files on the Dot instead."""
    out = []
    for name in VENDORWAKE_READER:
        src = os.path.join(os.path.dirname(os.path.abspath(pryon_stream)), name)
        if os.path.isfile(src):
            out += ['--data', '%s=/usr/local/lib/techo5/%s' % (src, name)]
    return out


def vendorwake_adds(pryon_stream, vendorwake_exec):
    """mkrootfs.py --add arguments (mode 0755, root-owned) for pryon_stream and vendorwake-exec.
    Stops the build with a clear message if either helper binary is missing."""
    pairs = ((pryon_stream, VENDORWAKE_DESTS[0][1]), (vendorwake_exec, VENDORWAKE_DESTS[1][1]))
    missing = [src for src, _ in pairs if not src or not os.path.isfile(src)]
    if missing:
        sys.exit('missing vendor-wake helper(s): %s\n'
                 'Build them from TECHO5 with tools/vendorwake/build.sh (requires Android NDK; '
                 'set NDK=/path/to/ndk) and copy to bin/, or pass --pryon-stream and --vendorwake-exec.'
                 % ', '.join(missing))
    out = []
    for src, dest in pairs:
        out += ['--add', '%s=%s' % (src, dest)]
    return out


# Each package list and the inputs folder that holds it.
PACKAGE_DIRS = (('rescue', 'apks-dot'), ('bt', 'apks-bt-dot'), ('rootfs', 'apks-rootfs-dot'))

# The lists only some boards' images carry, and their folders: the sign-in hotspot's dnsmasq on the boards
# that open one (packages-hotspot.txt: the Dot 2, the Echo 2nd gen, the Dot 3 and the Input), and hostapd
# on the Dot 3's and the Input's (packages-donut.txt), whose access point is hostapd's.
HOTSPOT_DIRS = (('hotspot', 'apks-hotspot-dot'),)
# The Echo Dot 4th gen's (packages-brownie.txt): ubiupdatevol for its boot volumes and misc.
BOARD_PACKAGE_DIRS = {'dot': HOTSPOT_DIRS, 'donut': HOTSPOT_DIRS + (('donut', 'apks-donut-dot'),),
                      'brownie': (('brownie', 'apks-brownie-dot'),),
                      # The Echo Pop: mtd-utils' UBI tools, as the Dot 4's.
                      'churro': (('brownie', 'apks-brownie-dot'),)}


def package_dirs(board):
    """The package lists and their folders a board's image is built from: everyone's, then its own."""
    return PACKAGE_DIRS + BOARD_PACKAGE_DIRS.get(board, ())


def apk_list(path):
    """The package files a list names (packages-*.txt): one a line, comments and blank lines aside."""
    with open(path) as f:
        return [l.strip() for l in f if l.strip().endswith('.apk') and not l.lstrip().startswith('#')]


# What the Echo Pop's image leaves out of the lists (fetch-churro-inputs.py skips the same): its kernel has no
# ext4, only UBIFS.
CHURRO_SKIP = ('e2fsprogs-', 'libcom_err-')


def apkdir_problem(list_path, d, skip=()):
    """What is wrong with the package folder d against its list, or '': it holds exactly the files the
    list names (less those starting with skip), versions and all, and the list names each package once."""
    want = [f for f in apk_list(list_path) if not f.startswith(skip)]
    names = {}
    for f in want:
        name = f[:-len('.apk')].rsplit('-', 2)[0]
        if name in names:
            return '%s names %s twice (%s and %s): one version of each package' % (list_path, name, names[name], f)
        names[name] = f
    have = set(n for n in os.listdir(d) if n.endswith('.apk')) if os.path.isdir(d) else set()
    if set(want) != have:
        return ('%s does not match %s (missing: %s; not listed: %s); tools/fetch-inputs.py in TECHO5'
                % (d, os.path.basename(list_path), ' '.join(sorted(set(want) - have)) or '-',
                   ' '.join(sorted(have - set(want))) or '-'))
    return ''


def main():
    j = os.path.join
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--daemon', required=True, help='echod built with -tags dot (-tags dot,donut for the Dot 3)')
    ap.add_argument('--board', choices=('dot', 'donut', 'cannoli', 'brownie', 'churro'), default='dot',
                    help='dot: the Echo Dot 2nd gen (biscuit, radar); donut: the Echo Dot 3rd gen and the Echo Input; '
                         'cannoli: the Echo Dot 5th gen; brownie: the Echo Dot 4th gen; churro: the Echo Pop (arm64)')
    ap.add_argument('--wpa-supplicant', default=j(REPO, 'build', 'wpa_supplicant', 'wpa_supplicant'),
                    help="with --board donut or cannoli: build-wpa-supplicant.sh's")
    ap.add_argument('--bt-modules', default=j(REPO, 'build', 'bt-modules'),
                    help="with --board donut: build-bt-modules.sh's cmac.ko, bluetooth.ko, hci_vhci.ko and rfcomm.ko; "
                         "with --board cannoli the default is build/cannoli-bt-modules, build-cannoli-bt-modules.sh's")
    ap.add_argument('--release', required=True, help='the version this root filesystem is, e.g. v0.6.0')
    ap.add_argument('--wmtup', default=j(REPO, 'bin', 'wmtup'))
    ap.add_argument('--ubiblock', default=j(REPO, 'bin', 'ubiblock'),
                    help="with --board cannoli: cmd/ubiblock's, which boot.sh mounts system_a through to adopt "
                         "the unit's speaker tuning")
    ap.add_argument('--btbridge', default=None, help='default: bin/btbridge, else build/btbridge/btbridge')
    ap.add_argument('--techo5', default=None,
                    help='TECHO5 checkout (default: $TECHO5 or ../techo5), used to find or build the vendor-wake helpers')
    ap.add_argument('--pryon-stream', default=None,
                    help='vendor-wake Pryon helper binary (default: bin/pryon_stream, else <techo5>/tools/vendorwake/out/pryon_stream)')
    ap.add_argument('--vendorwake-exec', default=None,
                    help='vendor-wake sandbox launcher binary (default: bin/vendorwake-exec, else <techo5>/tools/vendorwake/out/vendorwake-exec)')
    ap.add_argument('--librespot', default=j(REPO, 'bin', 'techo5-librespot'),
                    help="Spotify Connect's receiver: techo5's tools/linux/build-librespot.sh writes it as "
                         "bin/techo5-librespot-arm there; left out when missing")
    ap.add_argument('--shairport', default=j(REPO, 'bin', 'techo5-shairport-sync'),
                    help="AirPlay 2's receiver: techo5's tools/linux/build-shairport-sync.sh writes it as "
                         "bin/techo5-shairport-sync-arm there; with --nqptp, left out when either is missing")
    ap.add_argument('--nqptp', default=j(REPO, 'bin', 'techo5-nqptp'),
                    help="the clock AirPlay 2 needs, bin/techo5-nqptp-arm from the same build")
    ap.add_argument('--bluealsa', default=os.environ.get('TECHO5_BLUEALSA') or j(REPO, 'build', 'bluealsa', 'bluealsa'))
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or j(REPO, 'inputs'))
    ap.add_argument('--out', default=j(REPO, 'bin', 'techo5-dot-rootfs.tar.gz'))
    a = ap.parse_args()
    if a.board == 'churro':
        return main_churro(a)

    donut = a.board == 'donut'
    # The Echo Dot 4th gen (brownie) is built as the Echo Dot 5th gen is, with its own overlay
    # (rootfs-brownie), echod built with -tags dot,cannoli,brownie, no system_a adoption (so no
    # ubiblock), and Bluetooth only once a stack built for its 4.9 kernel is given (--bt-modules
    # with a load-order); without one the image has no Bluetooth.
    brownie = a.board == 'brownie'
    cannoli = a.board == 'cannoli' or brownie
    if a.btbridge is None:
        a.btbridge = j(REPO, 'bin', 'btbridge')
        if not os.path.exists(a.btbridge) and os.path.exists(j(REPO, 'build', 'btbridge', 'btbridge')):
            a.btbridge = j(REPO, 'build', 'btbridge', 'btbridge')
    busybox = j(a.inputs, 'busybox.static')
    if cannoli:
        if a.bt_modules == j(REPO, 'build', 'bt-modules'):
            a.bt_modules = j(REPO, 'build', 'brownie-bt-modules' if brownie else 'cannoli-bt-modules')
        order_file = j(a.bt_modules, 'load-order')
        if brownie and not os.path.exists(order_file):
            print('no %s: the image has no Bluetooth stack (none is built for the 4.9 kernel yet)' % order_file)
            order, modules = [], []
        elif not os.path.exists(order_file):
            sys.exit('missing %s (tools/linux/build-cannoli-bt-modules.sh)' % order_file)
        else:
            with open(order_file) as f:
                order = [l.strip() for l in f if l.strip()]
            modules = [j(a.bt_modules, m + '.ko') for m in order] + [order_file]
    else:
        modules = [j(a.bt_modules, m + '.ko') for m in ('cmac', 'bluetooth', 'hci_vhci', 'rfcomm')]
    bluealsa = [] if cannoli and not os.path.exists(a.bluealsa) else [a.bluealsa]
    if not bluealsa:
        print("no %s: Alpine's bluez-alsa 4.3.1 goes in (build-bluealsa.sh has the AAC fix)" % a.bluealsa)
    needs = [a.daemon, a.btbridge, busybox] + bluealsa + ([a.wpa_supplicant] + modules if donut or cannoli else [a.wmtup])
    if cannoli and not brownie:
        needs.append(a.ubiblock)
    for f in needs:
        if not os.path.exists(f):
            sys.exit('missing %s (docs/building.md says how to fetch or build it)' % f)
    pryon_stream, vendorwake_exec = resolve_vendorwake(a.pryon_stream, a.vendorwake_exec, a.techo5)
    vw_adds = vendorwake_adds(pryon_stream, vendorwake_exec) + vendorwake_reader_data(pryon_stream)
    print('btbridge: %s' % btbridge_text(a.btbridge))
    # The wake word models every unit offers: boot.sh adds any a unit is missing.
    models = [m for m in sorted(glob.glob(j(a.inputs, 'models', '*.tflite')) + glob.glob(j(a.inputs, 'models', '*.json')))
              if os.path.basename(m) not in ('terminator.tflite', 'terminator.json')]
    if not any(m.endswith('.tflite') for m in models):
        sys.exit('no wake word models in %s (tools/fetch-inputs.py in TECHO5)' % j(a.inputs, 'models'))
    alpine = sorted(glob.glob(j(a.inputs, 'alpine-minirootfs-*-armv7.tar.gz')))
    if not alpine:
        sys.exit('no Alpine armv7 minirootfs in %s (tools/fetch-inputs.py in TECHO5)' % a.inputs)
    # One base only: with an old one beside a new one, the first would be taken, and apk add does not
    # upgrade the packages a base already has.
    if len(alpine) > 1:
        sys.exit('more than one Alpine armv7 minirootfs in %s: keep only the one techo5lib.py names' % a.inputs)
    # Every package folder holds exactly its list: mkrootfs.py unpacks whatever is there, so a package
    # never fetched would be left out without a word, and a newer one fetched beside the old would be both.
    for lst, d in package_dirs(a.board):
        problem = apkdir_problem(j(HERE, 'packages-%s.txt' % lst), j(a.inputs, d))
        if problem:
            sys.exit(problem)
    try:
        commit = subprocess.run(['git', '-C', REPO, 'rev-parse', '--short', 'HEAD'], stdout=subprocess.PIPE).stdout.decode().strip()
    except OSError:
        commit = 'unknown'
    overlay = j(HERE, 'rootfs')
    tmp = None
    if donut or cannoli:
        # One overlay: the Dot 2's, with the board's own files over it.
        tmp = tempfile.mkdtemp()
        overlay = j(tmp, 'overlay')
        shutil.copytree(j(HERE, 'rootfs'), overlay, symlinks=True)
        shutil.copytree(j(HERE, 'rootfs-' + a.board), overlay, symlinks=True, dirs_exist_ok=True)
        if cannoli:
            # The Dot 2's way back is TWRP in recovery; the Dot 5's is a reboot (to-fireos).
            os.remove(j(overlay, 'usr', 'local', 'sbin', 'to-twrp'))
    cmd = [sys.executable, j(HERE, 'mkrootfs.py'), '--rootfs', alpine[0]]
    for _, d in package_dirs(a.board):
        cmd += ['--apkdir', j(a.inputs, d)]
    cmd += ['--add', busybox + '=/bin/busybox.static',
            '--add', a.daemon + '=/usr/local/bin/echod', '--add', a.btbridge + '=/usr/local/bin/btbridge'] + vw_adds + [
            '--overlay', overlay,
            # avahi announces only what the AirPlay and Spotify Connect receivers register, not SSH.
            '--drop', 'etc/avahi/services/ssh.service', '--drop', 'etc/avahi/services/sftp-ssh.service',
            # shairport-sync's remote control is root's alone (rootfs/etc/dbus-1/system.d/techo5-shairport-sync.conf):
            # the package's own policy, which lets any user send to it, goes.
            '--drop', 'etc/dbus-1/system.d/shairport-sync-dbus.conf',
            '--release', '%s %s (%s)' % ({'donut': 'techo5-donut', 'cannoli': 'techo5-cannoli',
                                          'brownie': 'techo5-brownie'}.get(a.board, 'techo5-dot'),
                                         a.release, commit), '-o', a.out]
    for b in bluealsa:
        cmd += ['--add', b + '=/usr/bin/bluealsa']
    if donut or cannoli:
        cmd += ['--add', a.wpa_supplicant + '=/sbin/wpa_supplicant']
        for m in modules:
            cmd += ['--data', '%s=/usr/lib/techo5/modules/%s' % (m, os.path.basename(m))]
    else:
        cmd += ['--add', a.wmtup + '=/usr/local/bin/wmtup']
    if cannoli and not brownie:
        cmd += ['--add', a.ubiblock + '=/usr/local/bin/ubiblock']
    # Each program built from others' sources carries its licenses (tools/linux/licenses) in /usr/share/licenses.
    def licenses(name):
        for f in sorted(glob.glob(j(HERE, 'licenses', name, '*'))):
            cmd.extend(['--data', '%s=/usr/share/licenses/%s/%s' % (f, name, os.path.basename(f))])
    if os.path.exists(a.librespot):
        cmd += ['--add', a.librespot + '=/usr/local/bin/techo5-librespot']
        licenses('librespot')
    else:
        print('no %s: the image will not offer Spotify Connect' % a.librespot)
    # AirPlay 2 on both boards: the daemon keeps the classic receiver where it can't run it (it also needs
    # the loopback and /dev/shm, from boot.sh, and the firewall's AirPlay 2 rules, techo5-firewall).
    if os.path.exists(a.shairport) and os.path.exists(a.nqptp):
        cmd += ['--add', a.shairport + '=/usr/local/bin/techo5-shairport-sync', '--add', a.nqptp + '=/usr/local/bin/techo5-nqptp']
        licenses('shairport-sync')
        licenses('ffmpeg')  # its decoders are linked into shairport-sync
        licenses('nqptp')
    else:
        print('no %s or %s: AirPlay will be the classic receiver' % (a.shairport, a.nqptp))
    for m in models:
        cmd += ['--data', '%s=/usr/share/techo5/models/%s' % (m, os.path.basename(m))]
    # TECHO5's own NOTICE: the open-source code, fonts, models and programs the image carries and their licenses.
    cmd += notice_data()
    rc = subprocess.run(cmd).returncode
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    if rc != 0:
        sys.exit('building the root filesystem failed')
    print('rootfs for release %s -> %s' % (a.release, a.out))


def main_churro(a):
    """The Echo Pop's image (--board churro): arm64, every driver in the kernel. Only what was given for arm64
    goes in: the armv7 defaults in bin/ and build/ are never taken."""
    j = os.path.join
    # Only --inputs given on the command line counts: TECHO5_INPUTS and the default are the armv7 Dots' inputs.
    explicit = any(x == '--inputs' or x.startswith('--inputs=') for x in sys.argv[1:])
    inputs = a.inputs if explicit else j(REPO, 'inputs-churro')
    out = a.out if any(x == '--out' or x.startswith('--out=') for x in sys.argv[1:]) else j(REPO, 'build', 'churro-rootfs.tar.gz')
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    busybox = j(inputs, 'busybox.static')
    for f in (a.daemon, busybox):
        if not os.path.exists(f):
            sys.exit('missing %s (tools/linux/fetch-churro-inputs.py fetches the inputs)' % f)
    # An ELF for AArch64 (e_machine 183 at offset 18): an armv7 program would not start on the Pop.
    for f, hint in ((a.daemon, 'build echod with GOARCH=arm64 -tags dot,cannoli,churro'),
                    (busybox, 'fetch-churro-inputs.py fetches the aarch64 one')):
        with open(f, 'rb') as fh:
            head = fh.read(20)
        if head[:4] != b'\x7fELF' or head[18:20] != (183).to_bytes(2, 'little'):
            sys.exit('%s is not an arm64 program: %s' % (f, hint))
    alpine = sorted(glob.glob(j(inputs, 'alpine-minirootfs-*-aarch64.tar.gz')))
    if len(alpine) != 1:
        sys.exit('want exactly one Alpine aarch64 minirootfs in %s (fetch-churro-inputs.py)' % inputs)
    for lst, d in package_dirs('churro'):
        problem = apkdir_problem(j(HERE, 'packages-%s.txt' % lst), j(inputs, d), CHURRO_SKIP)
        if problem:
            sys.exit(problem)
    firmware = [p for p in sorted(glob.glob(j(inputs, 'firmware', '**', '*'), recursive=True)) if os.path.isfile(p)]
    if not all(any(p.endswith(n) for p in firmware) for n in ('mt7663pr2h.bin', 'mt7663_n9_v3.bin', 'LICENCE.mediatek')):
        sys.exit('no MT7663 firmware in %s/firmware (fetch-churro-inputs.py)' % inputs)
    models = [m for m in sorted(glob.glob(j(inputs, 'models', '*.tflite')) + glob.glob(j(inputs, 'models', '*.json')))
              if os.path.basename(m) not in ('terminator.tflite', 'terminator.json')]
    if not any(m.endswith('.tflite') for m in models):
        sys.exit('no wake word models in %s' % j(inputs, 'models'))
    try:
        commit = subprocess.run(['git', '-C', REPO, 'rev-parse', '--short', 'HEAD'], stdout=subprocess.PIPE).stdout.decode().strip()
    except OSError:
        commit = 'unknown'
    tmp = tempfile.mkdtemp()
    try:
        overlay = j(tmp, 'overlay')
        shutil.copytree(j(HERE, 'rootfs'), overlay, symlinks=True)
        shutil.copytree(j(HERE, 'rootfs-churro'), overlay, symlinks=True, dirs_exist_ok=True)
        # The Dot 2's way back is TWRP; the Pop's is its own kernel's rescue (boot_b's t5-flash).
        os.remove(j(overlay, 'usr', 'local', 'sbin', 'to-twrp'))
        cmd = [sys.executable, j(HERE, 'mkrootfs.py'), '--rootfs', alpine[0]]
        for _, d in package_dirs('churro'):
            cmd += ['--apkdir', j(inputs, d)]
        cmd += ['--add', busybox + '=/bin/busybox.static', '--add', a.daemon + '=/usr/local/bin/echod',
                '--overlay', overlay,
                '--drop', 'etc/avahi/services/ssh.service', '--drop', 'etc/avahi/services/sftp-ssh.service',
                '--release', 'techo5-churro %s (%s)' % (a.release, commit), '-o', out]
        for p in firmware:
            rel = os.path.relpath(p, j(inputs, 'firmware')).replace(os.sep, '/')
            cmd += ['--data', '%s=/lib/firmware/%s' % (p, rel)]
        for m in models:
            cmd += ['--data', '%s=/usr/share/techo5/models/%s' % (m, os.path.basename(m))]
        cmd += notice_data()
        rc = subprocess.run(cmd).returncode
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if rc != 0:
        sys.exit('building the root filesystem failed')
    print('rootfs (churro, arm64) for release %s -> %s' % (a.release, out))


if __name__ == '__main__':
    main()
