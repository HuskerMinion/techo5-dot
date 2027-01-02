#!/usr/bin/env python3
"""Build the Echo Dot's root filesystem tarball: what a Dot running TECHO5 Linux installs into a slot.

    python3 tools/linux/build-dot-rootfs.py --daemon bin/echod-dot --release v0.0.0-test --out build/rootfs.tar.gz

Nothing of any one unit goes in: no firmware (each unit adopts its own into the store), no keys, no Wi-Fi,
no Home Assistant identity, so it can be published. The boot image is not in it: the installer builds that
per unit. Inputs (docs/building.md): the Alpine base, busybox.static, apks-dot/ and apks-bt-dot/ in
TECHO5_INPUTS (default inputs/), and bin/wmtup, build/bluealsa/bluealsa, and the vendor-wake helpers (pryon_stream and vendorwake-exec, built by TECHO5's tools/vendorwake/build.sh
with the Android NDK); bin/techo5-librespot when it is there, and bin/techo5-shairport-sync and
bin/techo5-nqptp (AirPlay 2) when both are. The arm64 boards differ (below).

--board donut builds the Echo Dot 3rd gen's instead: echod built with -tags dot,donut, the Dot 3's boot
scripts (rootfs-donut, over the Dot 2's), our wpa_supplicant (build-wpa-supplicant.sh) in place of
Alpine's, the Bluetooth stack its stock kernel lacks as modules (build-bt-modules.sh), and its own
packages (packages-donut.txt, apks-donut-dot/ in TECHO5_INPUTS: the sign-in hotspot's hostapd); no wmtup.
The Dot 2's and the Dot 3's both carry the hotspot's dnsmasq (packages-hotspot.txt, apks-hotspot-dot/).
The Echo Input (cupcake) is the Dot 3's board and runs this same root filesystem.

--board cannoli builds the Echo Dot 5th gen's: echod built with -tags dot,cannoli, its boot scripts
(rootfs-cannoli, over the Dot 2's), our wpa_supplicant, and the Bluetooth stack for its stock kernel
(build-cannoli-bt-modules.sh, with their load-order), cannoli_hwfixup.ko (build-cannoli-hwfixup.sh), which
install-cannoli.py takes out of it for the slot-B ramdisk, and ubiblock (through which boot.sh adopts the unit's
speaker tuning from system_a); no wmtup. Its Wi-Fi and Bluetooth driver and
firmware are the unit's own and stay out: the slot-B ramdisk, built from the unit's backup, adopts them
into the store at boot (init-cannoli). bluez-alsa is build-bluealsa.sh's.
--board churro builds the Echo Pop's (MT8519, arm64) for TECHO5's own Linux 6.18 kernel: an aarch64 Alpine
base and packages (fetch-churro-inputs.py, in inputs-churro/), echod built for arm64 with -tags
dot,cannoli,churro, its boot scripts (rootfs-churro, over the Dot 2's) and the MT7663 Wi-Fi/Bluetooth firmware
in /lib/firmware. Every driver is in the kernel, so no modules, no btbridge (hci0 is native) and no wmtup;
wpa_supplicant and bluez-alsa are Alpine's. It takes AirPlay 2 (arm64 programs), Spotify Connect (the 32-bit
librespot) and Amazon's wake engine helpers with their adopt script as --board brownie618 does (below). No ext4
tools (UBIFS only).

btbridge, on every board but the Echo Pop, and ubiblock, on the Echo Dot 5th gen, the Dot 4 on 6.18 and the Echo Pop, are echod itself:
/usr/local/bin/btbridge and /usr/local/bin/ubiblock are hard links to /usr/local/bin/echod, which runs
as the program it is named for (TECHO5's echod/cmd/internal/multicall), so the image carries one Go
runtime rather than three (#1073, techo5-dot#113). The daemon must be one that carries them (MULTICALL).
The image leaves out what its packages bring that nothing on the board uses (DROP_UNUSED), and has one
busybox: /bin/busybox is a hard link to /bin/busybox.static. After the build, check_image() reads the
tarball back: every library a program needs is there, nothing left in it names a library left out, and
the links are links.

--board laser builds the Echo 4th gen's: the Echo Dot 4th gen's with rootfs-laser over it, and three small
programs for its Zigbee and Thread radio, compiled here from tools/linux/rcp with the Android NDK (--ndk).

--board brownie618 builds the Echo Dot 4th gen's (MT8512, arm64) for TECHO5's Linux 6.18 kernel from the
same aarch64 inputs (inputs-churro/), with echod built for arm64 (-tags dot,cannoli,brownie) and its own
overlay (rootfs-brownie618, which adopts speaker tuning read-only from system_a via mtd-utils-ubi's ubiblock).
It also carries what the 4.9 Dot 4 does, and the build stops when any of it is missing (ARM64_BOARDS 'parts';
--board churro takes all of it the same way):
AirPlay 2 as arm64 programs (techo5's build-shairport-sync.sh -a arm64: bin/techo5-shairport-sync-arm64 and
bin/techo5-nqptp-arm64), and, as 32-bit programs that run under the 6.18 kernel's CONFIG_COMPAT, librespot
(bin/techo5-librespot) and Amazon's wake engine helpers (pryon_stream, vendorwake-exec and the setup page's
reader, vendorwake.wasm.gz and wasm_exec.js, from tools/vendorwake/build.sh). Its adopt script
(rootfs-618ubi) copies the engine from the unit's own Fire OS; nothing of Amazon's is in the image.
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


# The programs echod is too (TECHO5 echod/cmd/internal/multicall), found in it by package path: a daemon
# built before they were folded in has none of them.
MULTICALL = {'btbridge': b'echod/cmd/internal/btbridge', 'ubiblock': b'echod/cmd/internal/ubiblock'}


def multicall_links(daemon, names):
    """mkrootfs.py --link arguments for the programs in names, each a hard link to /usr/local/bin/echod,
    after checking the daemon carries them; and the btbridge one's -legacy-advertising, which the Echo Dot
    5th gen's techo5-bt reads from btbridge -h."""
    with open(daemon, 'rb') as f:
        data = f.read()
    missing = [n for n in names if MULTICALL[n] not in data]
    if missing:
        sys.exit('%s does not carry %s: build echod from TECHO5 with echod/cmd/internal/multicall '
                 '(-tags dot), which the image runs them from' % (daemon, ', '.join(missing)))
    if 'btbridge' in names and b'legacy-advertising' not in data:
        sys.exit("%s's btbridge has no -legacy-advertising" % daemon)
    out = []
    for n in names:
        out += ['--link', '/usr/local/bin/%s=/usr/local/bin/echod' % n]
    return out


# What a board's packages bring that nothing on it uses, left out of the image (mkrootfs.py --drop-unused,
# a pattern each; whichever board has the file). The Echo Dot 5th gen's slot must fit in the store beside
# Fire OS's data to update in place (#1073, techo5-dot#113). For a library, nothing reaches it through
# DT_NEEDED (tools/linux/elfdeps.py over the v1.0.110 image) and no file left in the image names it, as
# dlopen() would; check_image() checks the second again on every build. The sonames are what it looks for.
DROP_UNUSED = (
    # A RADIUS test client wpa_supplicant's package builds beside it; the Dots join networks with
    # wpa_supplicant, and nothing runs eapol_test.
    ('sbin/eapol_test', ()),
    # mtd-utils-ubi's UBIFS image maker (Echo Dot 4th gen): the Dot only updates volumes in place with
    # ubiupdatevol and never makes a UBIFS image, and mkfs.ubifs needs liblzo2, which the image doesn't carry.
    ('usr/sbin/mkfs.ubifs', ()),
    # BlueZ's HCI tracer (packages-bt.txt, for the rescue Bluetooth payload); nothing on the board runs it.
    ('usr/bin/btmon', ()),
    # BlueZ's Bluetooth mesh daemon and its tools, and json-c, which only they need: the Dots do no mesh.
    ('usr/lib/bluetooth/bluetooth-meshd', ()),
    ('usr/bin/mesh-cfg*', ()),
    ('usr/share/dbus-1/system-services/org.bluez.mesh.service', ()),
    ('usr/share/dbus-1/system.d/bluetooth-mesh.conf', ()),
    ('etc/bluetooth/mesh-main.conf', ()),
    ('usr/lib/libjson-c.so*', ('libjson-c.so',)),
    # BlueZ's socket testers and its MPRIS bridge (echod answers AVRCP itself), scanelf, a developer's ELF
    # reader, and libgpg-error's error-code printer.
    ('usr/bin/isotest', ()),
    ('usr/bin/l2test', ()),
    ('usr/bin/rctest', ()),
    ('usr/bin/bluemoon', ()),
    ('usr/bin/mpris-proxy', ()),
    ('etc/xdg/autostart/mpris-proxy.desktop', ()),
    ('usr/bin/scanelf', ()),
    ('usr/bin/gpg-error', ()),
    # GLib's own command-line tools: programs use the library, and no settings schemas are in the image.
    ('usr/bin/gio', ()),
    ('usr/bin/gdbus', ()),
    ('usr/bin/gsettings', ()),
    ('usr/bin/gapplication', ()),
    ('usr/bin/glib-compile-schemas', ()),
    # GObject introspection: the typelibs and their tools are for language bindings (Python, GJS), and
    # the image has none; libgirepository is needed only by the gi-* tools.
    ('usr/bin/gi-*', ()),
    ('usr/lib/girepository-1.0/*', ()),
    ('usr/lib/libgirepository-2.0.so*', ('libgirepository-2.0.so',)),
    # libevent, and avahi's binding to it: avahi-daemon and its clients use avahi's own loop.
    ('usr/lib/libavahi-libevent.so*', ('libavahi-libevent.so',)),
    ('usr/lib/libevent*-2.1.so*', ('libevent-2.1.so', 'libevent_core-2.1.so', 'libevent_extra-2.1.so',
                                   'libevent_openssl-2.1.so', 'libevent_pthreads-2.1.so')),
    # libnl's netlink families beyond genl (which wpa_supplicant, hostapd and iw use).
    ('usr/lib/libnl-idiag-3.so*', ('libnl-idiag-3.so',)),
    ('usr/lib/libnl-nf-3.so*', ('libnl-nf-3.so',)),
    ('usr/lib/libnl-route-3.so*', ('libnl-route-3.so',)),
    ('usr/lib/libnl-xfrm-3.so*', ('libnl-xfrm-3.so',)),
    # ALSA's topology library (for alsatplg, not in the image), GLib's empty libgthread, mpg123's output
    # and signal libraries (libmpg123 alone decodes), PCRE2's POSIX wrapper, libsoxr's libsamplerate
    # interface, and e2fsprogs' libss (for debugfs, not in the image).
    ('usr/lib/libatopology.so*', ('libatopology.so',)),
    ('usr/lib/libgthread-2.0.so*', ('libgthread-2.0.so',)),
    ('usr/lib/libout123.so*', ('libout123.so',)),
    ('usr/lib/libsyn123.so*', ('libsyn123.so',)),
    ('usr/lib/libpcre2-posix.so*', ('libpcre2-posix.so',)),
    ('usr/lib/libsoxr-lsr.so*', ('libsoxr-lsr.so',)),
    ('usr/lib/libss.so*', ('libss.so',)),
    # The Alpine base's zlib, left behind by the zlib package's newer one: libz.so.1 names the newer.
    ('usr/lib/libz.so.1.3.*', ()),
    # Alpine's package manager and the keys it checks packages with: an image is built whole and nothing on
    # the board installs packages (the add-ons bring their own apk). lib/apk/db stays: it says what is in here.
    ('sbin/apk', ()),
    ('usr/lib/libapk.so*', ('libapk.so',)),
    ('etc/apk/keys/*', ()),
    ('usr/share/apk/keys/*', ()),
    # e2fsprogs' filesystem maker and its settings, and the settings of e2scrub, which isn't in the image:
    # nothing on the board makes an ext4. e2fsck is another matter (DROP_NO_EXT4).
    ('sbin/mke2fs', ()),
    ('sbin/mkfs.ext[234]', ()),
    ('etc/mke2fs.conf', ()),
    ('etc/e2scrub.conf', ()),
)

# Left out too where userdata is UBIFS (the Echo Dot 5th gen, the Echo Dot 4th gen): e2fsck and its libraries.
# The Echo Dot 2nd gen's and 3rd gen's boot.sh check their ext4 userdata with it (lib/techo5-fsck.sh). The
# Echo 4th gen has ext4 as well: its boot.sh doesn't check it today, and its eMMC has the room.
DROP_NO_EXT4 = (
    ('sbin/e2fsck', ()),
    ('sbin/fsck.ext[234]', ()),
    ('usr/lib/libext2fs.so*', ('libext2fs.so',)),
    ('usr/lib/libe2p.so*', ('libe2p.so',)),
    ('usr/lib/libcom_err.so*', ('libcom_err.so',)),
)
NO_EXT4_BOARDS = ('cannoli', 'brownie')

# Left out of the armv7 images: spandsp and what only it needs. Alpine's bluealsa uses it to hide lost packets
# in mSBC, wideband speech on Bluetooth calls; build-bluealsa.sh's has no mSBC, as the Dots run A2DP only. The
# arm64 images carry Alpine's bluealsa, so they keep these.
DROP_NO_MSBC = (
    ('usr/lib/libspandsp.so*', ('libspandsp.so',)),
    ('usr/lib/libtiff.so*', ('libtiff.so',)),
    ('usr/lib/libjpeg.so*', ('libjpeg.so',)),
    ('usr/lib/libwebp.so*', ('libwebp.so',)),
    ('usr/lib/libsharpyuv.so*', ('libsharpyuv.so',)),
    ('usr/lib/libzstd.so*', ('libzstd.so',)),
)


def drop_list(board):
    """What the board's image leaves out."""
    return (DROP_UNUSED + (DROP_NO_EXT4 if board in NO_EXT4_BOARDS else ())
            + (() if board in ARM64_BOARDS else DROP_NO_MSBC))


def drop_unused_args(board):
    out = []
    for pattern, _ in drop_list(board):
        out += ['--drop-unused', pattern]
    return out


def check_image(path, links, board):
    """Reads the built tarball back and stops the build when something left out was still needed: a
    library a program in it needs through DT_NEEDED that is not there, a file still naming a library
    drop_list(board) left out, or one of links ({path: file it is a hard link to}) not a hard link to it."""
    import tarfile
    sys.path.insert(0, HERE)
    import elfdeps
    tree = elfdeps.read_tar(path)
    problems = []
    elfs, reached, _ = elfdeps.closure(tree)
    for p in sorted(reached):
        for n in elfs[p].needed:
            if n not in elfdeps.MUSL_BUILTIN and not any(elfdeps.resolve(tree, d + '/' + n) for d in elfdeps.LIBDIRS):
                problems.append('%s needs %s, which is not in the image' % (p, n))
    gone = [so.encode() for _, sonames in drop_list(board) for so in sonames]
    for p, (kind, data) in sorted(tree.items()):
        if kind != 'file' or p == 'lib/apk/db/installed':
            continue
        for so in gone:
            if so in data:
                problems.append('%s names %s, which the image leaves out (DROP_UNUSED)' % (p, so.decode()))
    with tarfile.open(path, 'r:*') as tf:
        members = {m.name.strip('/'): m for m in tf}
    for name, target in sorted(links.items()):
        m = members.get(name)
        if m is None or not m.islnk() or m.linkname.strip('/') != target:
            problems.append('%s is not a hard link to %s' % (name, target))
    if problems:
        sys.exit('the image is not whole:\n  ' + '\n  '.join(problems))


def check_has(path, names):
    """Reads the built tarball back and stops the build when one of names is not in it."""
    import tarfile
    with tarfile.open(path, 'r:*') as tf:
        have = {m.name.strip('/') for m in tf}
    missing = [n for n in names if n not in have]
    if missing:
        sys.exit('the image is not whole: it has no %s' % ', '.join(missing))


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


# The Echo 4th gen's Zigbee and Thread radio (rootfs-laser's techo5-rcp): TECHO5's own three small programs from
# tools/linux/rcp, installed in RADIO_DIR. Everything else of the radio's is the unit's own Fire OS's.
RADIO_DIR = '/usr/local/lib/techo5/rcp'
# file: its source, its mode's mkrootfs.py argument, and what clang needs besides RADIO_FLAGS.
RADIO_PROGRAMS = (
    ('libpwrsvc.so', 'pwrsvc.c', '--data', ('-shared', '-fPIC', '-Wl,-soname,libpwrsvc.so')),
    ('libpwr_timer.so', 'pwr_timer.c', '--data', ('-shared', '-fPIC', '-Wl,-soname,libpwr_timer.so')),
    ('rcp-exec', 'rcp-exec.c', '--add', ('-static', '-ffreestanding', '-marm')),
)
# No build id, compiler name or path goes in, so one NDK makes the same files every time.
RADIO_FLAGS = ('--target=armv7a-linux-androideabi25', '-Wall', '-Wextra', '-Werror', '-Os', '-fno-stack-protector',
               '-fno-ident', '-nostdlib', '-s', '-Wl,--build-id=none', '-Wl,--hash-style=both',
               '-Wl,-z,max-page-size=4096')


def ndk_clang(ndk=None):
    """The Android NDK's clang: from ndk, or $NDK, $ANDROID_NDK_HOME or the version release-dot.ps1 names."""
    ndk = (ndk or os.environ.get('NDK') or os.environ.get('ANDROID_NDK_HOME')
           or os.path.join(os.path.expanduser('~'), 'Android', 'Sdk', 'ndk', '28.2.13676358'))
    found = sorted(glob.glob(os.path.join(ndk, 'toolchains', 'llvm', 'prebuilt', '*', 'bin', 'clang'))
                   + glob.glob(os.path.join(ndk, 'toolchains', 'llvm', 'prebuilt', '*', 'bin', 'clang.exe')))
    if not found:
        sys.exit("no Android NDK in %s: the Echo 4th gen's radio programs are built with it, as the vendor-wake "
                 'helpers are (set NDK=/path/to/ndk or pass --ndk)' % ndk)
    return found[0]


def radio_programs(out_dir, ndk=None):
    """Builds RADIO_PROGRAMS into out_dir and returns mkrootfs.py's arguments for them."""
    clang = ndk_clang(ndk)
    args = []
    for name, src, kind, flags in RADIO_PROGRAMS:
        out = os.path.join(out_dir, name)
        rc = subprocess.run([clang] + list(RADIO_FLAGS + flags) + ['-o', out, os.path.join(HERE, 'rcp', src)]).returncode
        if rc != 0:
            sys.exit('building %s from tools/linux/rcp/%s failed' % (name, src))
        args += [kind, '%s=%s/%s' % (out, RADIO_DIR, name)]
    return args


# Each package list and the inputs folder that holds it.
PACKAGE_DIRS = (('rescue', 'apks-dot'), ('bt', 'apks-bt-dot'), ('rootfs', 'apks-rootfs-dot'))

# The lists only some boards' images carry, and their folders: the sign-in hotspot's dnsmasq on the boards
# that open one (packages-hotspot.txt: the Dot 2, the Echo 2nd gen, the Dot 3 and the Input), and hostapd
# on the Dot 3's and the Input's (packages-donut.txt), whose access point is hostapd's.
HOTSPOT_DIRS = (('hotspot', 'apks-hotspot-dot'),)
# The Echo Dot 4th gen's (packages-brownie.txt): ubiupdatevol for its boot volumes and misc.
BOARD_PACKAGE_DIRS = {'dot': HOTSPOT_DIRS, 'donut': HOTSPOT_DIRS + (('donut', 'apks-donut-dot'),),
                      # The Echo 3rd gen: the Dot 3's image with its own daemon.
                      'pascal': HOTSPOT_DIRS + (('donut', 'apks-donut-dot'),),
                      'brownie': (('brownie', 'apks-brownie-dot'),),
                      # The Echo Pop and the Echo Dot 4th gen on 6.18: mtd-utils' UBI tools, as the Dot 4's.
                      'churro': (('brownie', 'apks-brownie-dot'),),
                      # The Echo Plus 2nd gen: e2fsck, for its ext4 /data (packages-lidar.txt).
                      'lidar': (('lidar', 'apks-lidar-dot'),),
                      'brownie618': (('brownie', 'apks-brownie-dot'),)}


def package_dirs(board):
    """The package lists and their folders a board's image is built from: everyone's, then its own."""
    return PACKAGE_DIRS + BOARD_PACKAGE_DIRS.get(board, ())


def apk_list(path):
    """The package files a list names (packages-*.txt): one a line, comments and blank lines aside."""
    with open(path) as f:
        return [l.strip() for l in f if l.strip().endswith('.apk') and not l.lstrip().startswith('#')]


# What the Echo Pop's image leaves out of the lists (fetch-churro-inputs.py skips the same): its kernel has no
# ext4, only UBIFS. The Echo Plus 2nd gen gets them from its own list.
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


def main(argv=None):
    j = os.path.join
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--daemon', required=True, help='echod built with -tags dot (-tags dot,donut for the Dot 3, dot,donut,pascal for the Echo 3rd gen)')
    ap.add_argument('--board', choices=('dot', 'donut', 'pascal', 'cannoli', 'brownie', 'brownie618', 'laser', 'churro', 'lidar'), default='dot',
                    help='dot: the Echo Dot 2nd gen (biscuit, radar); donut: the Echo Dot 3rd gen and the Echo Input; '
                         'pascal: the Echo 3rd gen; '
                         'cannoli: the Echo Dot 5th gen; brownie: the Echo Dot 4th gen (4.9); '
                         'brownie618: the Echo Dot 4th gen on Linux 6.18 (arm64); laser: the Echo 4th gen; '
                         'churro: the Echo Pop (arm64); lidar: the Echo Plus 2nd gen (arm64)')
    ap.add_argument('--wpa-supplicant', default=j(REPO, 'build', 'wpa_supplicant', 'wpa_supplicant'),
                    help="with --board donut or cannoli: build-wpa-supplicant.sh's")
    ap.add_argument('--bt-modules', default=j(REPO, 'build', 'bt-modules'),
                    help="with --board donut: build-bt-modules.sh's cmac.ko, bluetooth.ko, hci_vhci.ko and rfcomm.ko; "
                         "with --board cannoli the default is build/cannoli-bt-modules, build-cannoli-bt-modules.sh's")
    ap.add_argument('--hwfixup', default=j(REPO, 'build', 'cannoli-hwfixup', 'cannoli_hwfixup.ko'),
                    help="with --board cannoli: build-cannoli-hwfixup.sh's module, which install-cannoli.py takes from the "
                         "root filesystem for slot B's ramdisk; without it the installer needs one given")
    ap.add_argument('--crumpet-bt-modules', default=j(REPO, 'build', 'crumpet-bt-modules'),
                    help="with --board donut: the same four for the 2019 Echo Dot 3's 32-bit kernel, "
                         "build-crumpet-bt-modules.sh's; without them the image has no Bluetooth audio there. "
                         "With --board pascal, whose kernel takes the same ones, they are required")
    ap.add_argument('--release', required=True, help='the version this root filesystem is, e.g. v0.6.0')
    ap.add_argument('--wmtup', default=j(REPO, 'bin', 'wmtup'))
    ap.add_argument('--techo5', default=None,
                    help='TECHO5 checkout (default: $TECHO5 or ../techo5), used to find or build the vendor-wake helpers')
    ap.add_argument('--pryon-stream', default=None,
                    help='vendor-wake Pryon helper binary (default: bin/pryon_stream, else <techo5>/tools/vendorwake/out/pryon_stream)')
    ap.add_argument('--vendorwake-exec', default=None,
                    help='vendor-wake sandbox launcher binary (default: bin/vendorwake-exec, else <techo5>/tools/vendorwake/out/vendorwake-exec)')
    ap.add_argument('--ndk', default=None,
                    help="with --board laser: the Android NDK that builds the radio's small programs (default: $NDK, "
                         '$ANDROID_NDK_HOME or ~/Android/Sdk/ndk/28.2.13676358)')
    ap.add_argument('--librespot', default=j(REPO, 'bin', 'techo5-librespot'),
                    help="Spotify Connect's receiver: techo5's tools/linux/build-librespot.sh writes it as "
                         "bin/techo5-librespot-arm there; left out when missing")
    ap.add_argument('--shairport', default=None,
                    help="AirPlay 2's receiver (default: bin/techo5-shairport-sync, on arm64 boards with AirPlay 2 "
                         "bin/techo5-shairport-sync-arm64): techo5's tools/linux/build-shairport-sync.sh writes it "
                         "as bin/techo5-shairport-sync-arm or -arm64 there; on 32-bit boards, with --nqptp, left "
                         "out when either is missing")
    ap.add_argument('--nqptp', default=None,
                    help="the clock AirPlay 2 needs, bin/techo5-nqptp (arm64: -arm64) from the same build")
    ap.add_argument('--thread-firmware', default=j(REPO, 'bin', 'lidar-ot-rcp.gbl'),
                    help="lidar: the radio's Thread firmware, as tools/linux/lidar-rcp/build.sh writes it")
    ap.add_argument('--bluealsa', default=os.environ.get('TECHO5_BLUEALSA') or j(REPO, 'build', 'bluealsa', 'bluealsa'))
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or j(REPO, 'inputs'))
    ap.add_argument('--out', default=j(REPO, 'bin', 'techo5-dot-rootfs.tar.gz'))
    a = ap.parse_args(raw_argv)
    if a.board in ARM64_BOARDS:
        return main_churro(a, raw_argv)
    a.shairport = a.shairport or j(REPO, 'bin', 'techo5-shairport-sync')
    a.nqptp = a.nqptp or j(REPO, 'bin', 'techo5-nqptp')

    # The Echo 3rd gen (pascal) has the 2019 Dot 3's kernel, storage and start: the Dot 3's image with echod built with
    # -tags dot,donut,pascal, its own mark, and only the Bluetooth modules its kernel takes.
    pascal = a.board == 'pascal'
    donut = a.board == 'donut' or pascal
    # The Echo Dot 4th gen (brownie) is built as the Echo Dot 5th gen is, with its own overlay
    # (rootfs-brownie), echod built with -tags dot,cannoli,brownie, no system_a adoption (so no
    # ubiblock), and Bluetooth only once a stack built for its 4.9 kernel is given (--bt-modules
    # with a load-order); without one the image has no Bluetooth.
    # The Echo 4th gen (laser) is the Echo Dot 4th gen's image with its own overlay over rootfs-brownie
    # (rootfs-laser: eMMC in place of UBI) and echod built with -tags dot,cannoli,brownie,laser.
    laser = a.board == 'laser'
    hwfixup = None
    brownie = a.board == 'brownie' or laser
    cannoli = a.board == 'cannoli' or brownie
    busybox = j(a.inputs, 'busybox.static')
    if cannoli:
        if a.bt_modules == j(REPO, 'build', 'bt-modules'):
            a.bt_modules = j(REPO, 'build', a.board + '-bt-modules')  # each kernel's own, never another board's
        order_file = j(a.bt_modules, 'load-order')
        if brownie and not os.path.exists(order_file):
            print('no %s: the image has no Bluetooth stack (tools/linux/build-brownie-bt-modules.sh builds the one for the Echo Dot 4th gen and the Echo 4th gen)' % order_file)
            order, modules = [], []
        elif not os.path.exists(order_file):
            sys.exit('missing %s (tools/linux/build-cannoli-bt-modules.sh)' % order_file)
        else:
            with open(order_file) as f:
                order = [l.strip() for l in f if l.strip()]
            modules = [j(a.bt_modules, m + '.ko') for m in order] + [order_file]
        if not brownie:
            hwfixup = a.hwfixup if os.path.exists(a.hwfixup) else None
            if not hwfixup:
                print('no %s: install-cannoli.py will need one given (tools/linux/build-cannoli-hwfixup.sh builds it)' % a.hwfixup)
        if brownie:
            # Built beside the Bluetooth modules, not in their load-order: boot.sh loads it by name, on the
            # Echo Dot 4th gen with clock and on the Echo 4th gen (laser).
            dsphold = j(a.bt_modules, 't5_dsphold.ko')
            if os.path.exists(dsphold):
                modules.append(dsphold)
            else:
                print('no %s: the image has no restart hold (tools/linux/build-brownie-bt-modules.sh builds it)' % dsphold)
    else:
        modules = [j(a.bt_modules, m + '.ko') for m in ('cmac', 'bluetooth', 'hci_vhci', 'rfcomm')]
    # The 2019 Echo Dot 3 (crumpet) runs the 2018 one's image on a 32-bit kernel: boot.sh loads its own four from
    # modules/crumpet there. All of them or none.
    crumpet_modules = [j(a.crumpet_bt_modules, os.path.basename(m)) for m in modules] if donut else []
    if pascal:
        modules = []  # the 2018 Dot 3's are 64-bit
    elif crumpet_modules and not os.path.isdir(a.crumpet_bt_modules):
        print('no %s: the image has no Bluetooth stack for the 2019 Echo Dot 3 '
              '(tools/linux/build-crumpet-bt-modules.sh builds it)' % a.crumpet_bt_modules)
        crumpet_modules = []
    needs = [a.daemon, busybox, a.bluealsa] + ([a.wpa_supplicant] + modules + crumpet_modules if donut or cannoli else [a.wmtup])
    for f in needs:
        if not os.path.exists(f):
            sys.exit('missing %s (docs/building.md says how to fetch or build it)' % f)
    if laser:
        ndk_clang(a.ndk)  # stops here without one
    pryon_stream, vendorwake_exec = resolve_vendorwake(a.pryon_stream, a.vendorwake_exec, a.techo5)
    vw_adds = vendorwake_adds(pryon_stream, vendorwake_exec) + vendorwake_reader_data(pryon_stream)
    # btbridge on every one of these boards, ubiblock on the Echo Dot 5th gen: echod, through a hard link.
    programs = ['btbridge'] + (['ubiblock'] if cannoli and not brownie else [])
    links = multicall_links(a.daemon, programs)
    print('btbridge: %s' % btbridge_text(a.daemon))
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
        if laser:
            shutil.copytree(j(HERE, 'rootfs-brownie'), overlay, symlinks=True, dirs_exist_ok=True)
        shutil.copytree(j(HERE, 'rootfs-' + ('donut' if pascal else a.board)), overlay, symlinks=True, dirs_exist_ok=True)
        if pascal:
            # What its installer looks for. The 2019 Dot 3's goes, so that its own installer and updater refuse this image.
            marks = j(overlay, 'etc', 'techo5', 'boards')
            os.rename(j(marks, 'crumpet'), j(marks, 'pascal'))
        if laser:
            # The Dot 4's boot-slot and TECHO5-only tools write UBI volumes (ubiupdatevol), which the
            # Echo 4th gen's eMMC has none of; its boot.sh marks no boot slot good.
            for f in ('techo5-bootslot', 'techo5-only'):
                os.remove(j(overlay, 'usr', 'local', 'sbin', f))
        if cannoli:
            # The Dot 2's way back is TWRP in recovery; the Dot 5's is a reboot (to-fireos).
            os.remove(j(overlay, 'usr', 'local', 'sbin', 'to-twrp'))
    cmd = [sys.executable, j(HERE, 'mkrootfs.py'), '--rootfs', alpine[0]]
    for _, d in package_dirs(a.board):
        cmd += ['--apkdir', j(a.inputs, d)]
    cmd += ['--add', busybox + '=/bin/busybox.static', '--add', a.daemon + '=/usr/local/bin/echod'] + vw_adds + links + [
            # One busybox: the static one, which boot.sh, init and slotctl run by name, under Alpine's
            # name too, which the applet symlinks point at (it has every applet Alpine's has).
            '--link', '/bin/busybox=/bin/busybox.static',
            '--overlay', overlay,
            # avahi announces only what the AirPlay and Spotify Connect receivers register, not SSH.
            '--drop', 'etc/avahi/services/ssh.service', '--drop', 'etc/avahi/services/sftp-ssh.service',
            ] + drop_unused_args(a.board) + [
            '--release', '%s %s (%s)' % ({'donut': 'techo5-donut', 'pascal': 'techo5-pascal', 'cannoli': 'techo5-cannoli',
                                          'brownie': 'techo5-brownie', 'laser': 'techo5-laser'}.get(a.board, 'techo5-dot'),
                                         a.release, commit), '-o', a.out]
    cmd += ['--add', a.bluealsa + '=/usr/bin/bluealsa']
    if donut or cannoli:
        cmd += ['--add', a.wpa_supplicant + '=/sbin/wpa_supplicant']
        for m in modules:
            cmd += ['--data', '%s=/usr/lib/techo5/modules/%s' % (m, os.path.basename(m))]
        if hwfixup:
            # Not in the load-order, so no slot loads it: the ramdisk has it loaded before a slot starts.
            cmd += ['--data', hwfixup + '=/usr/lib/techo5/modules/cannoli_hwfixup.ko']
        for m in crumpet_modules:
            cmd += ['--data', '%s=/usr/lib/techo5/modules/crumpet/%s' % (m, os.path.basename(m))]
    else:
        cmd += ['--add', a.wmtup + '=/usr/local/bin/wmtup']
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
    if laser:
        radio = j(tmp, 'radio')
        os.mkdir(radio)
        cmd += radio_programs(radio, a.ndk)
    rc = subprocess.run(cmd).returncode
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    if rc != 0:
        sys.exit('building the root filesystem failed')
    check_image(a.out, dict({'usr/local/bin/%s' % n: 'usr/local/bin/echod' for n in programs},
                            **{'bin/busybox': 'bin/busybox.static'}), a.board)
    if laser:
        check_has(a.out, ['usr/local/sbin/techo5-rcp'] + [RADIO_DIR.lstrip('/') + '/' + p[0] for p in RADIO_PROGRAMS])
    print('rootfs for release %s -> %s' % (a.release, a.out))


# The arm64 boards on TECHO5's Linux 6.18. 'parts': what the image carries besides Alpine, the daemon and the
# models, and the build stops when one of them is missing (arm64_extras): 'airplay' (AirPlay 2), 'spotify'
# (librespot), 'wake' (Amazon's wake engine helpers), 'adopt' (the script that copies Amazon's engine from a UBI
# board's own Fire OS, rootfs-618ubi; a board without UBI has it in its overlay).
ARM64_BOARDS = {
    'churro': {
        'parts': ('airplay', 'spotify', 'wake', 'adopt'),
        'overlay': 'rootfs-churro',
        'release': 'techo5-churro',
        'default_out': 'churro-rootfs.tar.gz',
        'tags': 'dot,cannoli,churro',
        'firmware': ('mt7663pr2h.bin', 'mt7663_n9_v3.bin', 'LICENCE.mediatek'),
    },
    # The Echo Plus 2nd gen on the mainline kernel of github.com/LeagueRaINi/lidar-mainline: its modules and
    # firmware are added by build-lidar-image.sh, not here.
    # Its adopt script is its own (rootfs-lidar): Fire OS is on the eMMC's system_a, with no UBI to read.
    'lidar': {
        'parts': ('airplay', 'spotify', 'wake'),
        'overlay': 'rootfs-lidar',
        'release': 'techo5-lidar',
        'default_out': 'lidar-rootfs.tar.gz',
        'tags': 'dot,lidar',
        'firmware': (),
        # The licenses of the kernel, its modules and wireless rules, which build-lidar-image.sh adds.
        'licenses': ('linux', 'wireless-regdb'),
        # What its kernel has to have, for the Security check in Home Assistant (TECHO5 internal/lib/seccheck).
        'baseline': 'lidar/hardening-baseline.json',
        # Where the radio's Thread firmware (--thread-firmware) goes, and its licenses.
        'radio': ('usr/share/techo5/radio/thread.gbl', 'thread-rcp'),
    },
    'brownie618': {
        'parts': ('airplay', 'spotify', 'wake', 'adopt'),
        'overlay': 'rootfs-brownie618',
        'release': 'techo5-brownie',
        'default_out': 'brownie618-rootfs.tar.gz',
        'tags': 'dot,cannoli,brownie',
        'firmware': ('mt7663pr2h.bin', 'mt7663_n9_v3.bin', 'LICENCE.mediatek'),
    },
}


# An ELF's class byte and e_machine: what the kernel would run it as.
ELF_ARM = (1, 40)
ELF_ARM64 = (2, 183)


def elf_kind(path):
    with open(path, 'rb') as f:
        head = f.read(20)
    if len(head) < 20 or head[:4] != b'\x7fELF':
        return None
    return head[4], int.from_bytes(head[18:20], 'little')


def arm64_extras(a, parts):
    """AirPlay 2, Spotify Connect and Amazon's wake engine helpers, those of them in parts, for an arm64 board:
    mkrootfs.py's arguments and the image paths they make. AirPlay 2's two are arm64 programs, linked against the image's libraries. The
    rest are 32-bit ARM and run under the kernel's CONFIG_COMPAT: librespot is static, pryon_stream loads the
    32-bit libraries of the unit's own Fire OS, and vendorwake-exec installs a seccomp filter that allows the
    32-bit ARM calls only (an arm64 build of it would be killed by its own filter). Stops the build, naming
    everything wrong, when one is missing or of the wrong kind."""
    j = os.path.join
    shairport = a.shairport or j(REPO, 'bin', 'techo5-shairport-sync-arm64')
    nqptp = a.nqptp or j(REPO, 'bin', 'techo5-nqptp-arm64')
    pryon_stream = vendorwake_exec = None
    if 'wake' in parts:
        pryon_stream, vendorwake_exec = resolve_vendorwake(a.pryon_stream, a.vendorwake_exec, a.techo5)
    build_vw = "TECHO5's tools/vendorwake/build.sh (Android NDK; NDK=/path/to/ndk)"
    build_ap = "TECHO5's tools/linux/build-shairport-sync.sh -a arm64"
    programs = []  # source, image path, the kind it must be, how to make it
    if 'airplay' in parts:
        programs += [(shairport, 'usr/local/bin/techo5-shairport-sync', ELF_ARM64, build_ap),
                     (nqptp, 'usr/local/bin/techo5-nqptp', ELF_ARM64, build_ap)]
    if 'spotify' in parts:
        programs.append((a.librespot, 'usr/local/bin/techo5-librespot', ELF_ARM,
                         "TECHO5's tools/linux/build-librespot.sh"))
    if 'wake' in parts:
        programs += [(pryon_stream, VENDORWAKE_DESTS[0][1].lstrip('/'), ELF_ARM, build_vw),
                     (vendorwake_exec, VENDORWAKE_DESTS[1][1].lstrip('/'), ELF_ARM, build_vw)]
    args, dests, problems = [], [], []
    for src, dest, kind, how in programs:
        name = dest.rsplit('/', 1)[1]
        if not os.path.isfile(src):
            problems.append('%s is missing (%s): build it with %s' % (name, src, how))
        elif elf_kind(src) != kind:
            problems.append('%s (%s) is not a %s program: build it with %s'
                            % (name, src, '64-bit arm64' if kind == ELF_ARM64 else '32-bit ARM', how))
        args += ['--add', '%s=/%s' % (src, dest)]
        dests.append(dest)
    for name in VENDORWAKE_READER if 'wake' in parts else ():
        src = j(os.path.dirname(os.path.abspath(pryon_stream)), name)
        if not os.path.isfile(src):
            problems.append('%s is missing (%s): build it with %s' % (name, src, build_vw))
        args += ['--data', '%s=/usr/local/lib/techo5/%s' % (src, name)]
        dests.append('usr/local/lib/techo5/' + name)
    if problems:
        sys.exit('the %s image is not built without all of its parts:\n  %s' % (a.board, '\n  '.join(problems)))
    licensed = (('shairport-sync', 'ffmpeg', 'nqptp') if 'airplay' in parts else ()) + (
        ('librespot',) if 'spotify' in parts else ())
    for name in licensed:  # ffmpeg: linked into shairport-sync
        for f in sorted(glob.glob(j(HERE, 'licenses', name, '*'))):
            args += ['--data', '%s=/usr/share/licenses/%s/%s' % (f, name, os.path.basename(f))]
    if 'adopt' in parts:
        dests.append('usr/local/sbin/techo5-vendor-wake-adopt')
    return args, dests


def main_churro(a, argv=None):
    """Arm64 6.18 images (--board churro, --board brownie618): every driver is in the kernel. Only what was
    given for arm64 goes in: the armv7 defaults in bin/ and build/ are never taken."""
    j = os.path.join
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    cfg = ARM64_BOARDS[a.board]
    # Only --inputs given on the command line counts: TECHO5_INPUTS and the default are the armv7 Dots' inputs.
    explicit = any(x == '--inputs' or x.startswith('--inputs=') for x in raw_argv)
    inputs = a.inputs if explicit else j(REPO, 'inputs-churro')
    out = a.out if any(x == '--out' or x.startswith('--out=') for x in raw_argv) else j(REPO, 'build', cfg['default_out'])
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    busybox = j(inputs, 'busybox.static')
    for f in (a.daemon, busybox):
        if not os.path.exists(f):
            sys.exit('missing %s (tools/linux/fetch-churro-inputs.py fetches the inputs)' % f)
    # An ELF for AArch64 (e_machine 183 at offset 18): an armv7 program would not start on arm64 6.18.
    for f, hint in ((a.daemon, 'build echod with GOARCH=arm64 -tags %s' % cfg['tags']),
                    (busybox, 'fetch-churro-inputs.py fetches the aarch64 one')):
        with open(f, 'rb') as fh:
            head = fh.read(20)
        if head[:4] != b'\x7fELF' or head[18:20] != (183).to_bytes(2, 'little'):
            sys.exit('%s is not an arm64 program: %s' % (f, hint))
    alpine = sorted(glob.glob(j(inputs, 'alpine-minirootfs-*-aarch64.tar.gz')))
    if len(alpine) != 1:
        sys.exit('want exactly one Alpine aarch64 minirootfs in %s (fetch-churro-inputs.py)' % inputs)
    for lst, d in package_dirs(a.board):
        problem = apkdir_problem(j(HERE, 'packages-%s.txt' % lst), j(inputs, d),
                                 () if lst == 'lidar' else CHURRO_SKIP)
        if problem:
            sys.exit(problem)
    firmware = [p for p in sorted(glob.glob(j(inputs, 'firmware', '**', '*'), recursive=True))
                if os.path.isfile(p)] if cfg['firmware'] else []
    if not all(any(p.endswith(n) for p in firmware) for n in cfg['firmware']):
        sys.exit('no MT7663 firmware in %s/firmware (fetch-churro-inputs.py)' % inputs)
    models = [m for m in sorted(glob.glob(j(inputs, 'models', '*.tflite')) + glob.glob(j(inputs, 'models', '*.json')))
              if os.path.basename(m) not in ('terminator.tflite', 'terminator.json')]
    if not any(m.endswith('.tflite') for m in models):
        sys.exit('no wake word models in %s' % j(inputs, 'models'))
    try:
        commit = subprocess.run(['git', '-C', REPO, 'rev-parse', '--short', 'HEAD'], stdout=subprocess.PIPE).stdout.decode().strip()
    except OSError:
        commit = 'unknown'
    extra_args, extra_dests = arm64_extras(a, cfg['parts'])
    # The adopt script reads system_a through echod's ubiblock: mtd-utils' own opens the volume for writing,
    # which the 6.18 kernel refuses there.
    programs = ['ubiblock'] if 'adopt' in cfg['parts'] else []
    tmp = tempfile.mkdtemp()
    try:
        overlay = j(tmp, 'overlay')
        shutil.copytree(j(HERE, 'rootfs'), overlay, symlinks=True)
        if 'adopt' in cfg['parts']:
            # Over the Dot 2's adopt script, which reads its eMMC.
            shutil.copytree(j(HERE, 'rootfs-618ubi'), overlay, symlinks=True, dirs_exist_ok=True)
        else:
            # The Dot 2's reads its own eMMC. Before the board's overlay, which may have one of its own.
            os.remove(j(overlay, 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt'))
        shutil.copytree(j(HERE, cfg['overlay']), overlay, symlinks=True, dirs_exist_ok=True)
        # The Dot 2's way back is TWRP; on 6.18 UBI boards it is the kernel's rescue (boot_b's t5-flash).
        os.remove(j(overlay, 'usr', 'local', 'sbin', 'to-twrp'))
        cmd = [sys.executable, j(HERE, 'mkrootfs.py'), '--rootfs', alpine[0]]
        for _, d in package_dirs(a.board):
            cmd += ['--apkdir', j(inputs, d)]
        cmd += ['--add', busybox + '=/bin/busybox.static', '--add', a.daemon + '=/usr/local/bin/echod',
                '--link', '/bin/busybox=/bin/busybox.static',
                '--overlay', overlay,
                '--drop', 'etc/avahi/services/ssh.service', '--drop', 'etc/avahi/services/sftp-ssh.service',
                ] + drop_unused_args(a.board) + [
                '--release', '%s %s (%s)' % (cfg['release'], a.release, commit), '-o', out]
        for p in firmware:
            rel = os.path.relpath(p, j(inputs, 'firmware')).replace(os.sep, '/')
            cmd += ['--data', '%s=/lib/firmware/%s' % (p, rel)]
        for m in models:
            cmd += ['--data', '%s=/usr/share/techo5/models/%s' % (m, os.path.basename(m))]
        if 'baseline' in cfg:
            dest = 'usr/share/techo5/security/baseline-%s.json' % a.board
            cmd += ['--data', '%s=/%s' % (j(HERE, cfg['baseline']), dest)]
            extra_dests.append(dest)
        licensed = cfg.get('licenses', ())
        if 'radio' in cfg:
            dest, lic = cfg['radio']
            if not os.path.isfile(a.thread_firmware):
                sys.exit("%s is missing: the radio's Thread firmware, which tools/linux/lidar-rcp/build.sh builds"
                         % a.thread_firmware)
            cmd += ['--data', '%s=/%s' % (a.thread_firmware, dest)]
            extra_dests.append(dest)
            licensed += (lic,)
        for lic in licensed:
            for f in sorted(glob.glob(j(HERE, 'licenses', lic, '*'))):
                cmd += ['--data', '%s=/usr/share/licenses/%s/%s' % (f, lic, os.path.basename(f))]
                extra_dests.append('usr/share/licenses/%s/%s' % (lic, os.path.basename(f)))
        cmd += notice_data()
        cmd += extra_args
        cmd += multicall_links(a.daemon, programs)
        rc = subprocess.run(cmd).returncode
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if rc != 0:
        sys.exit('building the root filesystem failed')
    links = {'usr/local/bin/' + p: 'usr/local/bin/echod' for p in programs}
    check_image(out, dict(links, **{'bin/busybox': 'bin/busybox.static'}), a.board)
    check_has(out, extra_dests)
    print('rootfs (%s, arm64) for release %s -> %s' % (a.board, a.release, out))


if __name__ == '__main__':
    main()
