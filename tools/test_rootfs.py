"""Tests for the root filesystem's build (linux/mkrootfs.py, linux/build-dot-rootfs.py) and what goes in
it, with no inputs fetched. Run: python3 -m unittest tools/test_rootfs.py"""
import importlib.util
import os
import re
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


mkrootfs = load('mkrootfs', os.path.join(HERE, 'linux', 'mkrootfs.py'))
build = load('build_dot_rootfs', os.path.join(HERE, 'linux', 'build-dot-rootfs.py'))


class PackageDirs(unittest.TestCase):
    """A package folder holds each package once, exactly as its list names it: two versions of one would
    both be unpacked, the later over the earlier, into an image no list describes."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def folder(self, name, *files):
        path = os.path.join(self.d, name)
        os.makedirs(path, exist_ok=True)
        for f in files:
            open(os.path.join(path, f), 'wb').close()
        return path

    def test_names(self):
        self.assertEqual(mkrootfs.apk_name('bluez-alsa-4.3.1-r0.apk'), 'bluez-alsa')
        self.assertEqual(mkrootfs.apk_name('libcrypto1.1-1.1.1w-r0.apk'), 'libcrypto1.1')
        self.assertEqual(mkrootfs.apk_name('alsa-lib-1.2.15.3-r0.apk'), 'alsa-lib')
        self.assertIsNone(mkrootfs.apk_name('notes.txt'))
        self.assertIsNone(mkrootfs.apk_name('odd.apk'))

    def test_each_package_once(self):
        a = self.folder('a', 'dbus-1.16.2-r2.apk', 'glib-2.88.4-r0.apk')
        b = self.folder('b', 'tzdata-2026a-r0.apk')
        self.assertEqual([os.path.basename(p) for p in mkrootfs.apk_files([a, b])],
                         ['dbus-1.16.2-r2.apk', 'glib-2.88.4-r0.apk', 'tzdata-2026a-r0.apk'])

    def test_two_versions_in_one_folder_stop_the_build(self):
        a = self.folder('a', 'dbus-1.16.2-r2.apk', 'dbus-1.16.4-r0.apk')
        with self.assertRaises(SystemExit) as e:
            mkrootfs.apk_files([a])
        self.assertIn('dbus is there twice', str(e.exception.code))

    def test_one_package_in_two_folders_stops_the_build(self):
        a = self.folder('a', 'dbus-1.16.2-r2.apk')
        b = self.folder('b', 'dbus-1.16.2-r2.apk')
        with self.assertRaises(SystemExit):
            mkrootfs.apk_files([a, b])

    def test_a_file_not_named_as_a_package_stops_the_build(self):
        with self.assertRaises(SystemExit):
            mkrootfs.apk_files([self.folder('a', 'dbus.apk')])

    def test_the_folder_against_its_list(self):
        lst = os.path.join(self.d, 'packages-x.txt')
        with open(lst, 'w') as f:
            f.write('# a comment\n\ndbus-1.16.2-r2.apk\nglib-2.88.4-r0.apk\n')
        self.assertEqual(build.apkdir_problem(lst, self.folder('ok', 'dbus-1.16.2-r2.apk', 'glib-2.88.4-r0.apk')), '')
        newer = build.apkdir_problem(lst, self.folder('newer', 'dbus-1.16.4-r0.apk', 'glib-2.88.4-r0.apk'))
        self.assertIn('missing: dbus-1.16.2-r2.apk', newer)
        self.assertIn('not listed: dbus-1.16.4-r0.apk', newer)
        self.assertIn('missing: dbus-1.16.2-r2.apk glib-2.88.4-r0.apk', build.apkdir_problem(lst, os.path.join(self.d, 'none')))
        with open(lst, 'a') as f:
            f.write('dbus-1.16.4-r0.apk\n')
        self.assertIn('names dbus twice', build.apkdir_problem(lst, self.folder('both', 'dbus-1.16.2-r2.apk',
                                                                                'dbus-1.16.4-r0.apk', 'glib-2.88.4-r0.apk')))

    def test_the_lists_in_the_repository(self):
        # Each list names each package once, and no package is in two lists. The Echo Plus 2nd gen's names the
        # ext4 tools, which the arm64 images leave out of packages-rootfs.txt (test_the_echo_plus_has_its_own_parts).
        seen = {}
        lists = list(build.PACKAGE_DIRS)
        for ds in build.BOARD_PACKAGE_DIRS.values():
            lists += [d for d in ds if d not in lists and d[0] != 'lidar']
        for lst, _ in lists:
            for f in build.apk_list(os.path.join(HERE, 'linux', 'packages-%s.txt' % lst)):
                name = mkrootfs.apk_name(f)
                self.assertIsNotNone(name, f)
                self.assertNotIn(name, seen, '%s in packages-%s.txt and packages-%s.txt' % (name, lst, seen.get(name)))
                seen[name] = lst


    def test_board_packages(self):
        # The sign-in hotspot's dnsmasq on the Dot 2's (and the Echo 2nd gen's) image and the Dot 3's, after
        # everyone's; hostapd on the Dot 3's only; neither on the Dot 5th gen's.
        self.assertEqual(build.package_dirs('cannoli'), build.PACKAGE_DIRS)
        dot, donut = build.package_dirs('dot'), build.package_dirs('donut')
        for dirs in (dot, donut):
            self.assertEqual(dirs[:len(build.PACKAGE_DIRS)], build.PACKAGE_DIRS)
            self.assertIn(('hotspot', 'apks-hotspot-dot'), dirs)
        self.assertNotIn(('donut', 'apks-donut-dot'), dot)
        self.assertIn(('donut', 'apks-donut-dot'), donut)
        self.assertEqual(build.package_dirs('pascal'), donut)  # the Echo 3rd gen's is the Dot 3's image
        names = lambda lst: [mkrootfs.apk_name(f) for f in build.apk_list(os.path.join(HERE, 'linux', 'packages-%s.txt' % lst))]
        self.assertEqual(names('hotspot'), ['dnsmasq'])
        self.assertEqual(names('donut'), ['hostapd'])

    def test_dnsmasq_user_on_the_hotspot_images(self):
        # dnsmasq drops root for techo5-dns (uid 90), in inet, as on the Shows (echod feature/portal): on the
        # Dot 2's boot (the Echo 2nd gen's too) and the Dot 3's.
        for board in ('rootfs', 'rootfs-donut'):
            with open(os.path.join(HERE, 'linux', board, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
                boot = f.read()
            self.assertIn("techo5-dns:x:90:90:techo5-dns:/var/empty:/sbin/nologin", boot, board)
            self.assertIn("s/:\\$/:techo5-dns/;t;s/\\$/,techo5-dns/", boot, board)

    def test_wifi_patch_marker(self):
        # The kernel's Wi-Fi fix for a Wi-Fi 6 phone joining the access point says it is there, read-only, at
        # the path echod's portal reads (here_dot.go), and keeps its fix.
        with open(os.path.join(HERE, 'linux', 'kernel-patches', '0050-wlan-ap-skip-ie-without-checker.patch'), encoding='utf-8') as f:
            patch = f.read()
        self.assertIn('+module_param(techo5_ap_ie_checked, bool, 0444);', patch)
        self.assertIn('+static bool techo5_ap_ie_checked = true;', patch)
        self.assertIn('/sys/module/wlan_mt/parameters/techo5_ap_ie_checked', patch)
        self.assertIn('&& rxAssocReqIETable[i].pfnVarifyIE) {', patch)


class Image(unittest.TestCase):
    def test_the_notice_goes_in(self):
        args = build.notice_data()
        self.assertEqual(args, ['--data', '%s=/usr/share/licenses/techo5/NOTICE' % os.path.join(REPO, 'NOTICE')])
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            self.assertIn('cmd += notice_data()', f.read())

    def test_every_license_text_in_the_notice_ends_with_a_blank_line(self):
        with open(os.path.join(REPO, 'NOTICE'), encoding='utf-8') as f:
            lines = f.read().split('\n')
        for i, line in enumerate(lines[:-1]):
            if line.strip() == 'SOFTWARE.':
                self.assertEqual(lines[i + 1], '', 'NOTICE line %d: no blank line after a license text' % (i + 2))

    def test_the_firewall_lets_igmp_in(self):
        # TECHO5 #779: a switch's IGMP queries, dropped, let the Dot's SSDP group membership time out.
        with open(os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'techo5-firewall'), encoding='utf-8') as f:
            script = f.read()
        for rule in ('iptables-legacy -A INPUT -p 2 -j ACCEPT', 'iptables-legacy -A INPUT -p udp --dport 1900 -j ACCEPT'):
            self.assertIn(rule, script)
            self.assertLess(script.index(rule), script.index('iptables-legacy -P INPUT DROP'), rule)
        self.assertNotIn('-p igmp', script)  # by number: nothing to look up

    def test_mdev_conf_keeps_shared_devices_usable(self):
        # techo5-dot #74: mdev -s without /etc/mdev.conf resets /dev/null and /dev/urandom to 0660 root:root.
        with open(os.path.join(HERE, 'linux', 'rootfs', 'etc', 'mdev.conf'), encoding='utf-8') as f:
            rules = {line.split()[0]: line.split()[1:] for line in f if line.strip() and not line.startswith('#')}
        for dev in ('null', 'zero', 'full', 'random', 'urandom', 'tty', 'ptmx'):
            self.assertEqual(rules.get(dev), ['0:0', '666'], dev)
        for builder in (os.path.join(HERE, 'dotimage.py'),
                        os.path.join(HERE, 'linux', 'build-image.sh'),
                        os.path.join(HERE, 'linux', 'build-cannoli-image.py')):
            with open(builder, encoding='utf-8') as f:
                self.assertIn('mdev.conf', f.read(), builder)

    def test_the_store_is_not_writable_by_other_users(self):
        # techo5-dot #75: TWRP's umask leaves the store 0777/0666; boot.sh and the installers lock it to root
        # without following symlinks left by another user.
        for board in ('rootfs', 'rootfs-donut', 'rootfs-cannoli', 'rootfs-brownie', 'rootfs-churro', 'rootfs-brownie618'):
            with open(os.path.join(HERE, 'linux', board, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
                boot = f.read()
            self.assertIn('$BB chmod 755 /', boot, board)
            self.assertIn('[ ! -L /store ] && $BB chmod go-w /store', boot, board)
            self.assertIn('[ ! -L $S ] && $BB chmod 700 $S', boot, board)
            self.assertIn('[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod go-w "$p"', boot, board)
            self.assertIn('for p in $S/slots/*.state; do\n\t\t[ -L "$p" ] && $BB rm -f "$p"', boot, board)
            self.assertIn('for p in /data/techo5-linux/*.log*; do\n\t[ -L "$p" ] && $BB rm -f "$p"', boot, board)
            self.assertIn('[ -e "$p" ] && [ ! -L "$p" ] && $BB chmod 600 "$p"', boot, board)
            if board != 'rootfs':
                self.assertIn('[ ! -L $STOREDIR ] && $BB chmod 700 $STOREDIR', boot, board)
        with open(os.path.join(HERE, 'install-dot.py'), encoding='utf-8') as f:
            installer = f.read()
        self.assertIn('umask 022', installer)
        self.assertIn('chmod 700 $S', installer)
        self.assertIn('chmod go-w /cache', installer)
        self.assertIn('chmod 700 /data/techo5-store', installer)
        self.assertIn('chmod 644 %s/linux.img', installer)
        with open(os.path.join(HERE, 'install-cannoli.py'), encoding='utf-8') as f:
            cannoli = f.read()
        self.assertIn("unit.checked('umask 022 && mkdir -p %s/slots", cannoli)
        self.assertIn("unit.checked('umask 022 && %s tar xzf", cannoli)

    def test_userdata_fsck_at_boot(self):
        import subprocess
        names = [mkrootfs.apk_name(f) for f in build.apk_list(os.path.join(HERE, 'linux', 'packages-rootfs.txt'))]
        for pkg in ('e2fsprogs', 'e2fsprogs-libs', 'libcom_err'):
            self.assertIn(pkg, names)
        fsck_sh = os.path.join(HERE, 'linux', 'rootfs', 'lib', 'techo5-fsck.sh')
        self.assertTrue(os.path.isfile(fsck_sh))
        for script in (fsck_sh,
                       os.path.join(HERE, 'linux', 'rootfs', 'etc', 'techo5', 'boot.sh'),
                       os.path.join(HERE, 'linux', 'rootfs-donut', 'etc', 'techo5', 'boot.sh')):
            r = subprocess.run(['sh', '-n', script], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        for board in ('rootfs', 'rootfs-donut'):
            with open(os.path.join(HERE, 'linux', board, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
                boot = f.read()
            self.assertLess(boot.index('t5_fsck_dev "$DATA"'), boot.index('$DATA /data'))
            self.assertIn('fsck-next-boot', boot)

    def test_userdata_fsck_skips_mounted_device(self):
        import subprocess
        import tempfile
        fsck_sh = os.path.join(HERE, 'linux', 'rootfs', 'lib', 'techo5-fsck.sh')
        with tempfile.TemporaryDirectory() as d:
            dev = os.path.join(d, 'mmcblk0p16')
            other = os.path.join(d, 'mmcblk0p1')
            for p in (dev, other):
                with open(p, 'wb') as f:
                    f.write(b'\0' * 4096)
            mounts = os.path.join(d, 'mounts')
            # Prefix neighbor (mmcblk0p1) must not match mmcblk0p16; exact match must skip before writing.
            with open(mounts, 'w', encoding='utf-8') as f:
                f.write(f'{other} /boot ext4 ro,relatime 0 0\n')
                f.write(f'{dev} / ext4 rw,noatime 0 0\n')
            bin_dir = os.path.join(d, 'bin')
            os.makedirs(bin_dir)
            fake_e2fsck = os.path.join(bin_dir, 'e2fsck')
            with open(fake_e2fsck, 'w', encoding='utf-8') as f:
                f.write('#!/bin/sh\necho ran >> "$CALLS"\nexit 8\n')
            os.chmod(fake_e2fsck, 0o755)
            run_dir = os.path.join(d, 'run')
            calls = os.path.join(d, 'calls')
            env = dict(os.environ, PATH=bin_dir + ':' + os.environ.get('PATH', ''),
                       T5_RUN=run_dir, T5_MOUNTS=mounts, T5_FSCK_ALLOW_FILE='1', CALLS=calls)
            r = subprocess.run(['sh', '-c', f'. "{fsck_sh}" && t5_fsck_dev "{dev}"'],
                               env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(os.path.exists(calls), 'e2fsck must not run on an already-mounted device')
            self.assertFalse(os.path.exists(os.path.join(run_dir, 'fsck-capable')))
            self.assertFalse(os.path.exists(os.path.join(run_dir, 'fsck-status')))

            # Unmounted device (not in mounts; only prefix neighbor mmcblk0p1 is mounted) still runs e2fsck.
            with open(mounts, 'w', encoding='utf-8') as f:
                f.write(f'{other} /boot ext4 ro,relatime 0 0\n')
            r2 = subprocess.run(['sh', '-c', f'. "{fsck_sh}" && t5_fsck_dev "{dev}" || true'],
                                env=env, capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0)
            self.assertTrue(os.path.exists(calls), 'prefix neighbor in /proc/mounts must not block fsck')

    def test_vendor_wake_adopt_scripts(self):
        import subprocess
        boards = {
            'rootfs': ('SYSTEMS="14 13"', 'mount -t ext4 -o ro,noatime'),
            'rootfs-donut': ('androidboot.slot_suffix=', 'mount -t ext4 -o ro,noatime'),
            'rootfs-brownie': ('ubiblock --create', 'ubiblock --remove', 'mount -t squashfs -o ro', 'slot-volumes'),
            'rootfs-laser': ('PARTNAME=', 'mount -t ext4 -o ro,noload'),
            'rootfs-cannoli': ('/usr/local/bin/ubiblock create', '/usr/local/bin/ubiblock remove',
                               'mount -t squashfs -o ro', 'slot-volumes'),
        }
        for board, markers in boards.items():
            path = os.path.join(HERE, 'linux', board, 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
            self.assertTrue(os.path.isfile(path), board)
            with open(path, 'rb') as f:
                raw = f.read()
            self.assertTrue(raw.startswith(b'#!/bin/sh\n'), board)
            self.assertNotIn(b'\r\n', raw, board)
            r = subprocess.run(['sh', '-n', path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, '%s: %s' % (board, r.stderr))
            text = raw.decode('utf-8')
            for marker in markers:
                self.assertIn(marker, text, '%s missing %r' % (board, marker))
            for common in (
                'LOCK=/run/techo5/vw-adopt.lock',
                'MNT=/run/techo5/vw-system',
                'vendor-wake.on',
                'libpryon.so',
                'no Fire OS system on this unit',
                "no Amazon wake engine in this unit's Fire OS",
                'timeout -s KILL 120 /usr/local/lib/techo5/vendorwake-exec adopt',
                'flock -n 9',
                'chmod go-w',
                "trap 'cleanup' EXIT",
            ):
                self.assertIn(common, text, '%s missing %r' % (board, common))

    def test_vendor_wake_adopt_arg_and_locale_validation(self):
        import re
        import subprocess
        bad_argvs = (
            ['--unknown'],
            ['extra'],
            ['--locales'],
            ['--locales', ''],
            ['--locales='],
            ['--locales', 'en-US', 'extra'],
            ['--locales', 'en-US', '--locales', 'en-GB'],
            ['--locales', '../etc'],
            ['--locales', 'en_US'],
            ['--locales', 'en-1'],
            ['--locales', 'en-123456789'],
            ['--locales', '12-US'],
            ['--locales', 'e'],
            ['--locales', 'engl'],
            ['--locales', 'en-US,'],
            ['--locales', ',en-US'],
            ['--locales', 'en-US,,en-GB'],
            ['--locales', 'en--US'],
            ['--locales', 'en-'],
            ['--locales', '-en'],
            ['--locales', 'en-US\nfoo'],
        )
        good_locales = ('en', 'en-US', 'en-US,en-GB', 'fil-PH,es-419,zh-Hans-CN', 'de-DE-1996')
        for board in ('rootfs', 'rootfs-donut', 'rootfs-brownie', 'rootfs-laser', 'rootfs-cannoli'):
            path = os.path.join(HERE, 'linux', board, 'usr', 'local', 'sbin', 'techo5-vendor-wake-adopt')
            for argv in bad_argvs:
                r = subprocess.run(['sh', path] + argv, capture_output=True, text=True)
                self.assertEqual(r.returncode, 2, '%s %r -> rc=%d stderr=%r' % (board, argv, r.returncode, r.stderr))
            with open(path, encoding='utf-8') as f:
                src = f.read()
            m = re.search(r'(?ms)^valid_locales\(\) \{\n.*?\n\}', src)
            self.assertIsNotNone(m, board)
            fn = m.group(0)
            for loc in good_locales:
                r = subprocess.run(['sh', '-c', 'LC_ALL=C\n' + fn + '\nvalid_locales "$1"', 'sh', loc],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, '%s valid locale %r failed' % (board, loc))
            if hasattr(os, 'geteuid') and os.geteuid() != 0:
                r = subprocess.run(['sh', path, '--locales', 'en-US,en-GB'], capture_output=True, text=True)
                self.assertEqual(r.returncode, 2, board)
                self.assertIn('must run as root', r.stderr, board)


    def test_vendorwake_reader_data(self):
        """The setup page's reader goes in from beside pryon_stream when built, and is left out when not."""
        with tempfile.TemporaryDirectory() as d:
            ps = os.path.join(d, 'pryon_stream')
            open(ps, 'wb').close()
            self.assertEqual(build.vendorwake_reader_data(ps), [])
            for n in build.VENDORWAKE_READER:
                open(os.path.join(d, n), 'wb').close()
            self.assertEqual(build.vendorwake_reader_data(ps), [
                '--data', os.path.join(d, 'vendorwake.wasm.gz') + '=/usr/local/lib/techo5/vendorwake.wasm.gz',
                '--data', os.path.join(d, 'wasm_exec.js') + '=/usr/local/lib/techo5/wasm_exec.js'])
    def test_vendor_wake_helpers_go_in_image(self):
        import sys
        import tarfile
        with tempfile.TemporaryDirectory() as d:
            ps = os.path.join(d, 'pryon_stream')
            ve = os.path.join(d, 'vendorwake-exec')
            with open(ps, 'wb') as f:
                f.write(b'\x7fELFps')
            with open(ve, 'wb') as f:
                f.write(b'\x7fELFve')
            self.assertEqual(
                build.vendorwake_adds(ps, ve),
                ['--add', ps + '=/usr/local/lib/techo5/pryon_stream',
                 '--add', ve + '=/usr/local/lib/techo5/vendorwake-exec'],
            )
            with self.assertRaises(SystemExit) as e:
                build.vendorwake_adds(os.path.join(d, 'missing'), ve)
            self.assertIn('NDK', str(e.exception.code))

            if sys.platform.startswith('linux'):
                saved_repo = build.REPO
                build.REPO = os.path.join(d, 'dot')
                self.addCleanup(setattr, build, 'REPO', saved_repo)
                t5 = os.path.join(d, 'techo5')
                vw = os.path.join(t5, 'tools', 'vendorwake')
                os.makedirs(vw)
                with open(os.path.join(vw, 'build.sh'), 'w', encoding='utf-8') as f:
                    f.write('#!/usr/bin/env bash\necho "error: NDK clang not found" >&2\nexit 1\n')
                with self.assertRaises(SystemExit) as e:
                    build.resolve_vendorwake(techo5=t5)
                self.assertIn('NDK', str(e.exception.code))

            # Assemble a minimal rootfs with mkrootfs.Root for each board overlay and check modes/ownership.
            with open(ps, 'rb') as f:
                ps_bytes = f.read()
            with open(ve, 'rb') as f:
                ve_bytes = f.read()
            for board in ('dot', 'donut', 'brownie', 'cannoli'):
                overlay = os.path.join(d, 'overlay-' + board)
                shutil.copytree(os.path.join(HERE, 'linux', 'rootfs'), overlay, symlinks=True)
                src_board = 'rootfs' if board == 'dot' else 'rootfs-' + board
                if board != 'dot':
                    shutil.copytree(os.path.join(HERE, 'linux', src_board), overlay,
                                    symlinks=True, dirs_exist_ok=True)
                r = mkrootfs.Root()
                r.file('/usr/local/lib/techo5/pryon_stream', ps_bytes, 0o755)
                r.file('/usr/local/lib/techo5/vendorwake-exec', ve_bytes, 0o755)
                r.add_dir(overlay)
                out = os.path.join(d, 'rootfs-%s.tar.gz' % board)
                r.finish(out)
                with open(os.path.join(HERE, 'linux', src_board, 'usr', 'local', 'sbin',
                                       'techo5-vendor-wake-adopt'), 'rb') as f:
                    want_script = f.read()
                with tarfile.open(out, 'r:gz') as tf:
                    members = {m.name.rstrip('/'): m for m in tf.getmembers()}
                    for rel in (
                        'usr/local/lib/techo5/pryon_stream',
                        'usr/local/lib/techo5/vendorwake-exec',
                        'usr/local/sbin/techo5-vendor-wake-adopt',
                    ):
                        self.assertIn(rel, members, (board, rel))
                        m = members[rel]
                        self.assertEqual(m.mode & 0o777, 0o755, (board, rel, oct(m.mode)))
                        self.assertEqual((m.uid, m.gid), (0, 0), (board, rel))
                        self.assertEqual(m.mode & 0o022, 0, (board, rel))
                    got_script = tf.extractfile(members['usr/local/sbin/techo5-vendor-wake-adopt']).read()
                    self.assertEqual(got_script, want_script, board)

        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            bsrc = f.read()
        self.assertIn('vw_adds = vendorwake_adds(pryon_stream, vendorwake_exec)', bsrc)
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        self.assertIn('pryon_stream', rsrc)
        self.assertIn('vendorwake-exec', rsrc)
        self.assertIn('techo5-vendor-wake-adopt', rsrc)

    def test_release_ships_the_echo_pop(self):
        # The Echo Pop's daemon, root filesystem, two kernels and their source are published, signed into
        # the manifest under its own key, and the kernels only with the sha256 their build logged.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        names = rsrc[rsrc.index('$names = '):rsrc.index('if ($ThirdPartySources) {', rsrc.index('$names = '))]
        for asset in ("'echod-arm64-churro'", '"techo5-churro-rootfs-$Version.tar.gz"', "'boot-churro-techo5.fit'",
                      "'boot-churro-flash.fit'", "'linux-6.18.56-techo5-mt8519-source.tar.xz'"):
            self.assertIn(asset, names)
        self.assertIn("-arm64-churro (Join-Path $out 'echod-arm64-churro') -rootfs-arm64-churro $rootfsChurro", rsrc)
        self.assertIn("-asset (Join-Path $out 'boot-churro-techo5.fit') -asset (Join-Path $out 'boot-churro-flash.fit')", rsrc)
        # The kernels' source too: the signed manifest authenticates every Echo Pop file the release publishes.
        manifest = rsrc[rsrc.index('& $Go run ./cmd/mkmanifest'):rsrc.index('$names = ')]
        for asset in ('boot-churro-techo5.fit', 'boot-churro-flash.fit', 'linux-6.18.56-techo5-mt8519-source.tar.xz'):
            self.assertIn("-asset (Join-Path $out '%s')" % asset, manifest)
        self.assertIn('Sha256 is required', rsrc)
        self.assertIn("Assert-PrebuiltIs $PrebuiltArm64Churro 'echod-arm64-churro'", rsrc)
        self.assertIn('--board churro --daemon', rsrc)

    def test_release_ships_the_echo_dot_4_on_618(self):
        # The Echo Dot 4th gen's 6.18 daemon, SquashFS image, kernel and its source are published and signed into
        # the manifest under the names install-brownie618.py asks for, or left out only when -NoBrownie618 says so.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        part = rsrc[rsrc.index('$brownie618Args = @()'):rsrc.index('$rootfsLaser = Join-Path $out')]
        self.assertIn('if (-not $NoBrownie618) {', part)
        self.assertIn('--board brownie618 --daemon', part)
        self.assertIn('mkimage-brownie618.py', part)
        for asset in ("'echod-arm64-brownie'", '"techo5-brownie618-rootfs-$Version.sqfs"',
                      '"techo5-boot-brownie618-$Version.fit"', "'linux-6.18.56-techo5-mt8512-source.tar.xz'"):
            self.assertIn(asset, part[part.index('$brownie618Names = @(\'echod'):])
        for flag in ('-arm64-brownie', '-rootfs-arm64-brownie618', '-brownie618-min-kernel-abi', '-brownie618-tree-flash-bytes'):
            self.assertIn("'%s'" % flag, part)
        self.assertIn("'-asset', $fitBrownie618, '-asset', $sourceBrownie618", part)
        self.assertIn('$names += $brownie618Names', rsrc)
        manifest = rsrc[rsrc.index('& $Go run ./cmd/mkmanifest'):rsrc.index('$names = ')]
        self.assertIn('-brownie-tree-flash-bytes $treeBrownie @brownie618Args', manifest)
        self.assertIn("Assert-PrebuiltIs $PrebuiltArm64Brownie 'echod-arm64-brownie'", rsrc)
        with open(os.path.join(HERE, 'install-brownie618.py'), encoding='utf-8') as f:
            self.assertIn("KERNEL_ASSET = 'techo5-boot-brownie618-%s.fit'", f.read())

    def test_release_gives_the_dot_4_and_5_the_small_spotify_receiver(self):
        # Beside Fire OS their images only just fit, so they take the receiver built for size, and a big one left
        # in its place is refused. Every other image keeps bin/techo5-librespot.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        builds = {}
        for line in rsrc.splitlines():
            if "'build-dot-rootfs.py')" in line and '--out $rootfs' in line:
                board = re.search(r'--board (\w+)', line)
                builds[board.group(1) if board else 'biscuit'] = '--librespot $LibrespotSmall' in line
        self.assertEqual({b for b, small in builds.items() if small}, {'cannoli', 'brownie', 'brownie618'})
        self.assertLessEqual({'biscuit', 'donut', 'laser', 'churro'}, set(builds))
        self.assertIn('if ($librespotBytes -gt 6000000) { throw', rsrc)
        self.assertLess(rsrc.index('$librespotBytes -gt'), rsrc.index('--board cannoli --daemon'))

    def test_release_ships_delta_packs(self):
        # The Echo Dot 4th and 5th gen root filesystems are published again as per-file packs with their
        # indexes (TECHO5 cmd/mkpack), signed into the manifest beside their tarballs (mkmanifest -delta,
        # which makes the index again from the tarball), uploaded, and checked again once published.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        names = rsrc[rsrc.index('$names = '):rsrc.index('if ($ThirdPartySources) {', rsrc.index('$names = '))]
        for board in ('cannoli', 'brownie'):
            for ext in ('idx.gz', 'pack'):
                self.assertIn('"techo5-%s-files-$Version.%s"' % (board, ext), names)
        self.assertIn('& $Go run ./cmd/mkpack -board $d[0] -version $Version -rootfs $d[1] -out-dir $out', rsrc)
        self.assertLess(rsrc.index('./cmd/mkpack -board'), rsrc.index('& $Go run ./cmd/mkmanifest'))
        manifest = rsrc[rsrc.index('& $Go run ./cmd/mkmanifest'):rsrc.index('$names = ')]
        self.assertIn('-delta "arm-cannoli=$($deltaCannoli[0]),$($deltaCannoli[1])"', manifest)
        self.assertIn('-delta "arm-brownie=$($deltaBrownie[0]),$($deltaBrownie[1])"', manifest)
        self.assertIn('-expires $ManifestExpires', manifest)
        self.assertIn('-sign-key $SignKey', manifest)
        after = rsrc[rsrc.index('& gh @ghArgs'):]
        self.assertIn('./cmd/mkpack -verify', after)
        # Checked from a directory of its own, so no older download is checked in place of the published files.
        self.assertIn('published-delta-$([DateTime]::UtcNow', after)
        self.assertNotIn('--clobber -p "techo5-*-files-', after)

    def test_release_ships_the_echo_4(self):
        # The Echo 4th gen's daemon and root filesystem are published and signed into the manifest under
        # its own key, which TECHO5's mkmanifest takes as -arm-laser and -rootfs-arm-laser.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        names = rsrc[rsrc.index('$names = '):rsrc.index('if ($ThirdPartySources) {', rsrc.index('$names = '))]
        for asset in ("'echod-arm-laser'", '"techo5-laser-rootfs-$Version.tar.gz"'):
            self.assertIn(asset, names)
        self.assertIn("-arm-laser (Join-Path $out 'echod-arm-laser') -rootfs-arm-laser $rootfsLaser", rsrc)
        self.assertIn("Assert-PrebuiltIs $PrebuiltArmLaser 'echod-arm-laser'", rsrc)
        self.assertIn('-tags dot,cannoli,brownie,laser', rsrc)
        self.assertIn('--board laser --bt-modules', rsrc)

    def test_release_ships_the_dot_4s_bluetooth_with_its_source(self):
        # The modules are GPL-2.0: they ship only with their complete source, and nothing but them does.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        names = rsrc[rsrc.index('$names = '):rsrc.index('if ($ThirdPartySources) {', rsrc.index('$names = '))]
        self.assertIn("'techo5-brownie-bt-modules-source.tar.xz'", names)
        self.assertIn('--board brownie --bt-modules $BrownieBtModules', rsrc)
        self.assertIn('if (Compare-Object $wantKo $koInBrownie) { throw', rsrc)
        # The Echo 4th gen takes the same modules; the build checks them against its kernel as well.
        self.assertIn('--board laser --bt-modules $BrownieBtModules', rsrc)
        self.assertIn('if (Compare-Object $wantKoLaser $koInLaser) { throw', rsrc)
        self.assertIn('t5_dsphold', rsrc[rsrc.index('$wantKoLaser = '):rsrc.index('$koInLaser = ')])
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            self.assertIn("a.bt_modules = j(REPO, 'build', a.board + '-bt-modules')", f.read())
        with open(os.path.join(HERE, 'linux', 'build-brownie-bt-modules.sh'), encoding='utf-8') as f:
            build = f.read()
        self.assertIn('= --source-tarball ]', build)
        self.assertIn('bluetooth\\nhci_vhci\\nrfcomm\\n', build)
        self.assertIn('for img in "$BOOTIMG" "$CLOCKIMG" "$LASERIMG"; do', build)

    def test_release_ships_the_dot_5s_hwfixup_with_its_source(self):
        # GPL-2.0, and the installer takes it out of the root filesystem: the pinned file, its source beside it.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        self.assertIn('--bt-modules $CannoliBtModules --hwfixup $CannoliHwfixup --librespot', rsrc)
        self.assertLess(rsrc.index('if ($hwfixupGot -ne $hwfixupWant) { throw'), rsrc.index('--board cannoli --daemon'))
        self.assertLess(rsrc.index('if ($shipped -cne $here) { throw "$CannoliBtModulesSource'), rsrc.index('--board cannoli --daemon'))
        with open(os.path.join(HERE, 'install-cannoli.py'), encoding='utf-8') as f:
            self.assertIn("ROOTFS_HWFIXUP = 'usr/lib/techo5/modules/' + HWFIXUP", f.read())
        self.assertIn("if ($inCannoli -notcontains 'usr/lib/techo5/modules/cannoli_hwfixup.ko') { throw", rsrc)
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            self.assertIn("hwfixup + '=/usr/lib/techo5/modules/cannoli_hwfixup.ko'", f.read())
        with open(os.path.join(HERE, 'linux', 'build-cannoli-bt-modules.sh'), encoding='utf-8') as f:
            build = f.read()
        for name in ('cannoli_hwfixup.c', 'ring_id.h', 'Kbuild'):
            self.assertIn('"$HERE/cannoli-hwfixup/%s"' % name, build)
        # boot.sh loads the load-order's modules only: the ramdisk has loaded this one before.
        with open(os.path.join(HERE, 'linux', 'rootfs-cannoli', 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
            self.assertIn('for m in $($BB cat $BTMODS/load-order', f.read())

    def test_release_ships_the_2019_dot_3s_bluetooth_with_its_source(self):
        # The 2019 Echo Dot 3rd gen runs the 2018 one's image on a 32-bit kernel, with modules of its own: they go
        # where boot.sh looks for them there, and the release has them only with their complete source.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        names = rsrc[rsrc.index('$names = '):rsrc.index('if ($ThirdPartySources) {', rsrc.index('$names = '))]
        self.assertIn("'techo5-crumpet-bt-modules-source.tar.xz'", names)
        self.assertIn('--bt-modules $BtModules --crumpet-bt-modules $CrumpetBtModules --out $rootfsDonut', rsrc)
        self.assertIn('if ($inDonut -notcontains "usr/lib/techo5/modules/crumpet/$m.ko") { throw', rsrc)
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            self.assertIn("'%s=/usr/lib/techo5/modules/crumpet/%s' % (m, os.path.basename(m))", f.read())
        with open(os.path.join(HERE, 'linux', 'rootfs-donut', 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
            boot = f.read()
        self.assertIn('BTMODS=/usr/lib/techo5/modules${CRUMPET:+/crumpet}', boot)
        mods = re.search(r'for m in (.*); do\n\t+\$BB insmod \$BTMODS/', boot).group(1).split()
        with open(os.path.join(HERE, 'linux', 'build-crumpet-bt-modules.sh'), encoding='utf-8') as f:
            build = f.read()
        kos = re.search(r'^KOS=\((.*)\)$', build, re.M).group(1).split()
        self.assertEqual(sorted(os.path.basename(k)[:-3] for k in kos), sorted(mods))
        # A 64-bit module, or one for another version, would not load: the build stops on it.
        self.assertIn('"4.4.22+ SMP preempt mod_unload ARMv7 p2v8 "', build)
        for f in ('crumpet.patch', 'crumpet.fragment', 'compat-4.4.22.h'):
            self.assertTrue(os.path.exists(os.path.join(HERE, 'linux', 'bt-modules', f)))
            self.assertIn('cp "$HERE/bt-modules/%s" "src/' % f, build)

    def test_release_ships_the_echo_3(self):
        # The Echo 3rd gen's image is the Dot 3's with its own daemon and mark: under its own key, as a tarball and as a
        # pack, and left out as a whole with -NoPascal.
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        part = rsrc[rsrc.index('$pascalArgs = @()'):rsrc.index('$rootfsCannoli = Join-Path')]
        self.assertIn('if (-not $NoPascal) {', part)
        self.assertIn('--board pascal --daemon', part)
        self.assertIn('--crumpet-bt-modules $CrumpetBtModules --out $rootfsPascal', part)
        for name in ("'echod-arm-pascal'", '"techo5-pascal-rootfs-$Version.tar.gz"', '"techo5-pascal-files-$Version.idx.gz"',
                     '"techo5-pascal-files-$Version.pack"', "'etc/techo5/boards/pascal'", "'-arm-pascal'", "'-rootfs-arm-pascal'",
                     "'-delta'"):
            self.assertIn(name, part)
        self.assertIn("if ($inPascal -contains 'etc/techo5/boards/crumpet') { throw", part)
        manifest = rsrc[rsrc.index('& $Go run ./cmd/mkmanifest'):rsrc.index('$names = ')]
        self.assertIn('@pascalArgs', manifest)
        self.assertIn('$names += $pascalNames', rsrc)
        self.assertEqual(rsrc.count('$pascalDeltas'), 4)  # empty, filled, packed, and checked once published
        self.assertIn('-tags dot,donut,pascal', rsrc)
        self.assertIn("Assert-PrebuiltIs $PrebuiltArmPascal 'echod-arm-pascal'", rsrc)

    @unittest.skipIf(os.name == 'nt', 'needs a POSIX shell')
    def test_the_echo_3_is_known_as_a_nand_board(self):
        # By its product id, as the 2019 Dot 3 is: its Fire OS is a UBI volume, and neither has a partition to write
        # that brings Fire OS back.
        import subprocess
        sbin = os.path.join(HERE, 'linux', 'rootfs-donut', 'usr', 'local', 'sbin')
        with open(os.path.join(sbin, 'techo5-vendor-wake-adopt'), encoding='utf-8') as f:
            adopt = f.read()
        adopt = adopt[adopt.index('NAND=\n'):adopt.index('if [ -n "$NAND" ]')]
        with open(os.path.join(sbin, 'to-android'), encoding='utf-8') as f:
            android = f.read()
        android = android[:android.index('if [ "$1" != --yes ]')]
        with tempfile.TemporaryDirectory() as t:
            ident = os.path.join(t, 'id')
            for typeid, nand, guide in (('A3FX4UWTP28V1P', '1', 'install-pascal.md'), ('A1RABVCI4QCIKC', '1', 'install-crumpet.md'),
                                        ('A32DOYMUN6DTXA', '', None), ('A1JJ0KFC4ZPNJ3', '', None)):
                with open(ident, 'wb') as f:
                    f.write(typeid.encode() + b'\0')
                run = lambda s: subprocess.run(['sh', '-c', s.replace('/proc/idme/device_type_id', ident)], capture_output=True, text=True)
                self.assertEqual(run('bb() { "$@"; }\n' + adopt + 'echo "$NAND"').stdout.strip(), nand, typeid)
                r = run(android)
                self.assertEqual(r.returncode, 1 if guide else 0, typeid)
                self.assertIn(guide or '', r.stdout)

    def test_both_dot_3s_build_the_same_bluetooth_code(self):
        # One maintained tree for the 64-bit and the 32-bit modules: a newer tag goes in both scripts.
        pins = []
        for name in ('build-bt-modules.sh', 'build-crumpet-bt-modules.sh'):
            with open(os.path.join(HERE, 'linux', name), encoding='utf-8') as f:
                src = f.read()
            pins.append(re.findall(r'^CIP(?:_TAG|_COMMIT)?=.*$', src, re.M))
            self.assertIn('cp "$HERE/bt-modules/compat-4.4.22.h" src/net/bluetooth/techo5-compat.h', src)
            self.assertIn('techo5-bluetooth-from-cip.txt', src)
        self.assertEqual(3, len(pins[0]))
        self.assertEqual(pins[0], pins[1])

    def test_churro_boot_gives_wlan0_an_address_of_its_own(self):
        # Every Pop's wlan0 comes up on the chip's default address, so two on one network share a lease
        # (techo5-dot#197): the address is set before the supplicant starts, and the script is in the image.
        path = os.path.join(HERE, 'linux', 'rootfs-churro', 'etc', 'techo5', 'boot.sh')
        with open(path, encoding='utf-8') as f:
            boot = f.read()
        mac = '[ -e /sys/class/net/wlan0 ] && /usr/local/sbin/techo5-wlan-mac > /dev/null'
        self.assertIn(mac, boot)
        self.assertLess(boot.index('while [ $i -lt 30 ] && [ ! -e /sys/class/net/wlan0 ]'), boot.index(mac))
        self.assertLess(boot.index('$BB mkdir -p /run/techo5'), boot.index(mac))
        self.assertLess(boot.index(mac), boot.index('IP=$(T5_V6_EARLY=1 /usr/local/sbin/techo5-net)'))
        script = os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'techo5-wlan-mac')
        with open(script, encoding='utf-8') as f:
            src = f.read()
        self.assertIn('KEPT=/data/techo5-linux/wlan-mac', src)
        self.assertIn("a=02$($BB od -An -N5 -tx1 /dev/urandom | $BB tr -d ' \\n')", src)

    def test_churro_boot_keeps_amazons_engine_current_as_the_dot_4_does(self):
        boots = []
        for board in ('rootfs-brownie618', 'rootfs-churro'):
            with open(os.path.join(HERE, 'linux', board, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
                boot = f.read()
            at = boot.index('\nadopt_vendor_wake() {\n')
            boots.append(boot[at:boot.index('\nadopt_vendor_wake\nlock_store\n', at)])
            self.assertLess(at, boot.index('/run/techo5/ready\n'), board)
        self.assertEqual(boots[0], boots[1])

    def test_churro_boot_panics_on_oops(self):
        import subprocess
        path = os.path.join(HERE, 'linux', 'rootfs-churro', 'etc', 'techo5', 'boot.sh')
        r = subprocess.run(['sh', '-n', path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding='utf-8') as f:
            boot = f.read()
        panic_line = '[ -w /proc/sys/kernel/panic ] && echo 10 > /proc/sys/kernel/panic'
        oops_line = '[ -w /proc/sys/kernel/panic_on_oops ] && echo 1 > /proc/sys/kernel/panic_on_oops'
        self.assertIn(panic_line, boot)
        self.assertIn(oops_line, boot)
        self.assertLess(boot.index('mounted /proc'), boot.index(panic_line))
        self.assertLess(boot.index(panic_line), boot.index(oops_line))
        self.assertLess(boot.index(oops_line), boot.index('mounted /sys'))

    def test_every_boot_script_hardens_the_kernel(self):
        linux = os.path.join(HERE, 'linux')
        line = '\n[ -w /proc/sys/kernel/kptr_restrict ] && echo 2 > /proc/sys/kernel/kptr_restrict\n'
        sysrq = '\n[ -w /proc/sys/kernel/sysrq ] && echo 0 > /proc/sys/kernel/sysrq\n'
        bpf = ('\n\techo 2 > /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null ||\n'
               '\t\techo 1 > /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null || true\n')
        seen = 0
        for name in sorted(os.listdir(linux)):
            path = os.path.join(linux, name, 'etc', 'techo5', 'boot.sh')
            if not os.path.isfile(path):
                continue
            seen += 1
            with self.subTest(name), open(path, encoding='utf-8') as f:
                boot = f.read()
                self.assertEqual(boot.count(line), 1)
                self.assertEqual(boot.count(sysrq), 1)
                self.assertEqual(boot.count(bpf), 1)
        self.assertGreaterEqual(seen, 7)

    def test_the_dot_2_and_the_echo_2_start_bluetoothd_for_connections(self):
        """The Dot 2nd gen and the Echo 2nd gen share a boot.sh, and bluetoothd gets -E on both."""
        with open(os.path.join(HERE, 'linux', 'rootfs', 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
            boot = f.read()
        self.assertRegex(boot, r'(?m)^TECHO5_BT_CONNECT=1 /usr/local/sbin/techo5-bt ')

    def test_a_chip_the_kernel_has_bluetooth_on_is_not_opened_twice(self):
        """On LibreEcho's 6.1 a second opening through btbridge took the whole radio down, Wi-Fi with it (#211):
        the kernel's own hci0 is used there, and only with TECHO5's patch in it."""
        import subprocess
        with open(os.path.join(HERE, 'linux', 'rootfs', 'usr', 'local', 'sbin', 'techo5-bt'), encoding='utf-8') as f:
            bt = f.read()
        m = re.search(r'(?ms)^STP_HCI=\ncase \$\(readlink -f /sys/class/bluetooth/hci0.*?^esac$', bt)
        self.assertIsNotNone(m)
        self.assertLess(m.end(), bt.index('if [ -n "$TECHO5_BT_NATIVE" ]'))
        stp = 'devices/virtual/stpbt/stpbt/hci0'
        for target, fixed, want in ((stp, None, ''), (stp, 'N', ''), (stp, 'Y', 'native=1 stp=1'),
                                    ('devices/virtual/bluetooth/hci0', None, 'native= stp='), (None, None, 'native= stp=')):
            with tempfile.TemporaryDirectory() as d, self.subTest(target=target, fixed=fixed):
                d = os.path.realpath(d)
                hci = os.path.join(d, 'class', 'hci0')
                os.makedirs(os.path.dirname(hci))
                if target:
                    os.makedirs(os.path.join(d, target))
                    os.symlink(os.path.join(d, target), hci)
                if fixed:
                    os.makedirs(os.path.join(d, 'module', 'stp_chrdev_bt', 'parameters'))
                    with open(os.path.join(d, 'module', 'stp_chrdev_bt', 'parameters', 'techo5_hci'), 'w') as f:
                        f.write(fixed + '\n')
                script = 'say() { :; }\nTECHO5_BT_NATIVE=\n%s\necho native=$TECHO5_BT_NATIVE stp=$STP_HCI' % (
                    m.group(0).replace('/sys/class/bluetooth/hci0', hci).replace('/sys/module', d + '/module'))
                r = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, want))

    def test_the_echo_2_is_told_apart_wherever_its_type_id_is(self):
        """The Echo 2nd gen's 3.18 kernel has the type id in /proc/idme and the device tree both, 6.1 only in the latter."""
        import subprocess
        with open(os.path.join(HERE, 'linux', 'rootfs', 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
            m = re.search(r'(?m)^BOARD=biscuit\n.*BOARD=radar$', f.read())
        self.assertIsNotNone(m)
        with open(os.path.join(HERE, 'linux', 'init'), encoding='utf-8') as f:
            usb = re.search(r'(?m)^\tif (\[ .*device_type_id.*\]); then$', f.read())
        self.assertIsNotNone(usb)  # the USB name init gives the unit asks the same way
        radar, biscuit = b'A7WXQPH584YP\0', b'A3S5BH2HU6VAYF\0'
        for idme, tree, want in ((radar, radar, 'radar'), (radar, None, 'radar'), (None, radar, 'radar'),
                                 (biscuit, biscuit, 'biscuit'), (biscuit, None, 'biscuit'), (None, None, 'biscuit')):
            with tempfile.TemporaryDirectory() as d:
                script = '%s\necho $BOARD\nBOARD=biscuit\n%s && BOARD=radar' % (m.group(0), usb.group(1))
                for path, name, data in (('/proc/idme/device_type_id', 'idme', idme),
                                         ('/proc/device-tree/idme/device_type_id/value', 'tree', tree)):
                    if data is not None:
                        with open(os.path.join(d, name), 'wb') as f:
                            f.write(data)
                    script = script.replace(path, name)
                r = subprocess.run(['sh', '-c', 'BB=\n%s\necho $BOARD' % script], capture_output=True, text=True, cwd=d)
                self.assertEqual(r.stdout.split(), [want, want], (idme, tree))

    def test_boot_keeps_all_its_log_lines(self):
        """boot.sh lifts the kernel's /dev/kmsg limit for its own start, on every board, then puts it back."""
        linux = os.path.join(HERE, 'linux')
        knob = '[ -w /proc/sys/kernel/printk_devkmsg ] && echo %s > /proc/sys/kernel/printk_devkmsg\n'
        seen = 0
        for name in sorted(os.listdir(linux)):
            path = os.path.join(linux, name, 'etc', 'techo5', 'boot.sh')
            if not os.path.isfile(path):
                continue
            seen += 1
            with self.subTest(name), open(path, encoding='utf-8') as f:
                boot = f.read()
                on, off, ready = '\n' + knob % 'on', '\n' + knob % 'ratelimit', '\nsay "ready at '
                for text in (on, off, ready):
                    self.assertEqual(boot.count(text), 1)
                self.assertLess(boot.index('mount -t proc proc /proc'), boot.index(on))
                self.assertLess(boot.index(on), boot.index('\nsay() {'))
                self.assertLess(boot.index(ready), boot.index(off))
        self.assertGreaterEqual(seen, 7)

    def test_brownie618_boot_script_and_adopt_audio(self):
        import re
        import subprocess
        path = os.path.join(HERE, 'linux', 'rootfs-brownie618', 'etc', 'techo5', 'boot.sh')
        inittab = os.path.join(HERE, 'linux', 'rootfs-brownie618', 'etc', 'inittab')
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.path.isfile(inittab))
        with open(path, 'rb') as f:
            raw = f.read()
        self.assertNotIn(b'\r\n', raw)
        r = subprocess.run(['sh', '-n', path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        boot = raw.decode('utf-8')

        # Early sysctl hardening before mounted /sys.
        kptr_line = '[ -w /proc/sys/kernel/kptr_restrict ] && echo 2 > /proc/sys/kernel/kptr_restrict'
        panic_line = '[ -w /proc/sys/kernel/panic ] && echo 10 > /proc/sys/kernel/panic'
        oops_line = '[ -w /proc/sys/kernel/panic_on_oops ] && echo 1 > /proc/sys/kernel/panic_on_oops'
        for line in (kptr_line, panic_line, oops_line):
            self.assertIn(line, boot)
        self.assertLess(boot.index('mounted /proc'), boot.index(kptr_line))
        self.assertLess(boot.index(kptr_line), boot.index(panic_line))
        self.assertLess(boot.index(panic_line), boot.index(oops_line))
        self.assertLess(boot.index(oops_line), boot.index('mounted /sys'))

        # Built-in g_serial, wlan0 wait + $S/wlan-mac override + T5_V6_EARLY=1, native BT, trial guard, no mark-good.
        self.assertNotIn('usb_console()', boot)
        self.assertIn('[ -e /dev/ttyGS0 ]', boot)
        self.assertIn('$S/wlan-mac', boot)
        self.assertIn('IP=$(T5_V6_EARLY=1 /usr/local/sbin/techo5-net)', boot)
        self.assertIn('TECHO5_BT_NATIVE=1 TECHO5_BT_CONNECT=1 /usr/local/sbin/techo5-bt', boot)
        self.assertIn('if [ -e /run/techo5/hold ]; then', boot)
        self.assertIn('techo5-brownie boot: slot $SLOT on trial never became healthy; restarting to leave it', boot)
        self.assertNotIn('techo5-churro boot:', boot)
        self.assertNotIn('techo5-bootslot', boot)
        self.assertNotIn('mark-good', boot)

        # Functional test of adopt_audio(): MUST run even when $S/slot-volumes is "system_b",
        # and skip when $S/audio-algorithms/AFE.cfg exists or $S/slot-volumes is "system_a".
        m_ubivol = re.search(r'(?ms)^ubivol\(\) \{\n.*?\n\}', boot)
        m_adopt = re.search(r'(?ms)^adopt_audio\(\) \{\n.*?\n\}', boot)
        self.assertIsNotNone(m_ubivol)
        self.assertIsNotNone(m_adopt)
        with tempfile.TemporaryDirectory() as d:
            store = os.path.join(d, 'store', 'techo5')
            os.makedirs(store)
            open(os.path.join(store, '.techo5-store'), 'wb').close()
            with open(os.path.join(store, 'slot-volumes'), 'w', encoding='utf-8') as f:
                f.write('system_b\n')
            sys_ubi = os.path.join(d, 'sys', 'class', 'ubi', 'ubi0_3')
            os.makedirs(sys_ubi)
            with open(os.path.join(sys_ubi, 'name'), 'w', encoding='utf-8') as f:
                f.write('system_a\n')
            sys_block = os.path.join(d, 'sys', 'block')
            os.makedirs(sys_block)
            dev_dir = os.path.join(d, 'dev')
            os.makedirs(dev_dir)
            open(os.path.join(dev_dir, 'ubi0_3'), 'wb').close()
            run_dir = os.path.join(d, 'run', 'techo5')
            os.makedirs(run_dir)
            mounts = os.path.join(d, 'mounts')
            with open(mounts, 'w', encoding='utf-8') as f:
                f.write('ubi0:system_b /store/techo5/slots/b ubifs rw,noatime 0 0\n')
            sqfs_src = os.path.join(d, 'sqfs_src', 'system', 'vendor', 'etc', 'audio-algorithms')
            os.makedirs(sqfs_src)
            with open(os.path.join(sqfs_src, 'AFE.cfg'), 'w', encoding='utf-8') as f:
                f.write('afe-tuning=1\n')
            with open(os.path.join(sqfs_src, 'Singleton_DEQ.cfg'), 'w', encoding='utf-8') as f:
                f.write('deq-tuning=1\n')
            calls = os.path.join(d, 'calls.log')
            bin_dir = os.path.join(d, 'bin')
            os.makedirs(bin_dir)

            fake_ubiblock = os.path.join(bin_dir, 'ubiblock')
            with open(fake_ubiblock, 'w', encoding='utf-8') as f:
                f.write(
                    '#!/bin/sh\n'
                    'echo "ubiblock $*" >> "$CALLS"\n'
                    'if [ "$1" = "create" ]; then\n'
                    '  : > "$FAKE_SYS_BLOCK/ubiblock0_3"\n'
                    '  : > "$FAKE_DEV/ubiblock0_3"\n'
                    'elif [ "$1" = "remove" ]; then\n'
                    '  rm -f "$FAKE_SYS_BLOCK/ubiblock0_3" "$FAKE_DEV/ubiblock0_3"\n'
                    'else exit 2\n'
                    'fi\n'
                )
            os.chmod(fake_ubiblock, 0o755)

            fake_bb = os.path.join(bin_dir, 'fake_bb')
            with open(fake_bb, 'w', encoding='utf-8') as f:
                f.write(
                    '#!/bin/sh\n'
                    'cmd=$1; shift\n'
                    'case "$cmd" in\n'
                    '  mount)\n'
                    '    echo "mount $*" >> "$CALLS"\n'
                    '    # last arg is mountpoint\n'
                    '    for mp; do :; done\n'
                    '    cp -r "$SQFS_ROOT"/* "$mp"/\n'
                    '    exit 0\n'
                    '    ;;\n'
                    '  umount)\n'
                    '    echo "umount $*" >> "$CALLS"\n'
                    '    rm -rf "$1"/*\n'
                    '    exit 0\n'
                    '    ;;\n'
                    '  mdev|sync|sleep)\n'
                    '    exit 0\n'
                    '    ;;\n'
                    '  *)\n'
                    '    exec "$cmd" "$@"\n'
                    '    ;;\n'
                    'esac\n'
                )
            os.chmod(fake_bb, 0o755)

            # Rewrite absolute paths inside the extracted functions to the temp sandbox.
            harness_fns = (m_ubivol.group(0) + '\n' + m_adopt.group(0))
            harness_fns = harness_fns.replace('/sys/class/ubi/', os.path.join(d, 'sys', 'class', 'ubi') + '/')
            harness_fns = harness_fns.replace('/sys/block/', sys_block + '/')
            harness_fns = harness_fns.replace('/proc/mounts', mounts)
            harness_fns = harness_fns.replace('/run/techo5/', run_dir + '/')
            harness_fns = harness_fns.replace('/usr/local/bin/ubiblock', fake_ubiblock)
            harness_fns = harness_fns.replace('/dev/', dev_dir + '/')
            # Skip `[ ! -b $blk ]` wait in non-root sandbox since fake ubiblock creates a regular file.
            harness_fns = harness_fns.replace('[ ! -b $blk ]', '[ ! -e $blk ]')

            script = (
                'set -e\n'
                f'BB="{fake_bb}"\n'
                f'S="{store}"\n'
                'AA="$S/audio-algorithms"\n'
                'say() { echo "say: $*" >> "$CALLS"; }\n'
                + harness_fns +
                '\nadopt_audio\n'
            )
            env = dict(
                os.environ,
                PATH=bin_dir + ':' + os.environ.get('PATH', ''),
                CALLS=calls,
                FAKE_SYS_BLOCK=sys_block,
                FAKE_DEV=dev_dir,
                SQFS_ROOT=os.path.join(d, 'sqfs_src'),
            )
            res = subprocess.run(['sh', '-c', script], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertTrue(os.path.isfile(os.path.join(store, 'audio-algorithms', 'AFE.cfg')))
            self.assertTrue(os.path.isfile(os.path.join(store, 'audio-algorithms', 'Singleton_DEQ.cfg')))
            with open(calls, encoding='utf-8') as f:
                log = f.read()
            self.assertIn('ubiblock create ' + os.path.join(dev_dir, 'ubi0_3'), log)
            self.assertIn('mount -t squashfs -o ro ' + os.path.join(dev_dir, 'ubiblock0_3'), log)
            self.assertIn('umount ' + os.path.join(run_dir, 'system_a'), log)
            self.assertIn('ubiblock remove ' + os.path.join(dev_dir, 'ubi0_3'), log)

            # Second call skips immediately because AFE.cfg now exists.
            os.remove(calls)
            res2 = subprocess.run(['sh', '-c', script], env=env, capture_output=True, text=True)
            self.assertEqual(res2.returncode, 0)
            self.assertFalse(os.path.exists(calls))

            # If AFE.cfg is absent and slot-volumes names system_a, adopt_audio skips touching system_a.
            shutil.rmtree(os.path.join(store, 'audio-algorithms'))
            with open(os.path.join(store, 'slot-volumes'), 'w', encoding='utf-8') as f:
                f.write('system_a\n')
            res3 = subprocess.run(['sh', '-c', script], env=env, capture_output=True, text=True)
            self.assertEqual(res3.returncode, 0)
            self.assertFalse(os.path.exists(calls))
            self.assertFalse(os.path.exists(os.path.join(store, 'audio-algorithms')))

    def test_brownie618_sets_the_room_light_window(self):
        # The 6.18 tsl2772 driver starts the TSL2572 at its shortest window (2.73 ms), where room light
        # reads 0 lux: the boot sets about 200 ms at gain 8 on the sensor found by name, before the
        # daemon starts (measured on the unit 2026-12-21).
        import re
        import subprocess
        path = os.path.join(HERE, 'linux', 'rootfs-brownie618', 'etc', 'techo5', 'boot.sh')
        with open(path, encoding='utf-8') as f:
            boot = f.read()
        self.assertIn('= tsl2572 ]', boot)
        self.assertIn('echo 0.690690 > "$d/in_intensity0_integration_time"', boot)
        self.assertIn('echo 120 > "$d/in_intensity0_calibscale"', boot)
        self.assertLess(boot.index('in_intensity0_integration_time'), boot.index('$BB touch /run/techo5/ready'))
        # Run the block against a fake sysfs: only the tsl2572 gets the window.
        m = re.search(r'# --- Room light:.*?\ndone\n', boot, re.S)
        self.assertIsNotNone(m)
        with tempfile.TemporaryDirectory() as d:
            for n, name in (('iio:device0', 'mt6359-auxadc'), ('iio:device1', 'tsl2572')):
                os.makedirs(os.path.join(d, n))
                with open(os.path.join(d, n, 'name'), 'w') as f:
                    f.write(name + '\n')
            block = m.group(0).replace('/sys/bus/iio/devices', d)
            r = subprocess.run(['sh', '-c', 'BB=; say() { :; }\n' + block], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(os.path.join(d, 'iio:device1', 'in_intensity0_integration_time')) as f:
                self.assertEqual(f.read().strip(), '0.690690')
            with open(os.path.join(d, 'iio:device1', 'in_intensity0_calibscale')) as f:
                self.assertEqual(f.read().strip(), '120')
            self.assertFalse(os.path.exists(os.path.join(d, 'iio:device0', 'in_intensity0_integration_time')))

    def test_build_dot_rootfs_brownie618(self):
        import tarfile
        self.assertEqual(build.package_dirs('brownie618'), build.package_dirs('churro'))
        self.assertIn(('brownie', 'apks-brownie-dot'), build.package_dirs('brownie618'))
        with tempfile.TemporaryDirectory() as d:
            inputs, daemon = arm64_inputs(d, 'brownie618')
            extras = arm64_extra_files(d)

            # Rejects a 32-bit armv7 daemon (e_machine 40) on --board brownie618.
            bad_daemon = os.path.join(d, 'echod-armv7')
            make_elf(bad_daemon, 40)
            out = os.path.join(d, 'brownie618-rootfs.tar.gz')
            with self.assertRaises(SystemExit) as e:
                build.main(['--board', 'brownie618', '--daemon', bad_daemon, '--release', 'v0.0.0-test',
                            '--inputs', inputs, '--out', out] + extra_args(extras))
            self.assertIn('not an arm64 program', str(e.exception.code))

            # Builds brownie618 rootfs tarball cleanly and sets techo5-brownie release + overlay.
            build.main(['--board', 'brownie618', '--daemon', daemon, '--release', 'v0.0.0-test',
                        '--inputs', inputs, '--out', out] + extra_args(extras))
            self.assertTrue(os.path.isfile(out))
            with tarfile.open(out, 'r:gz') as tf:
                members = {m.name.rstrip('/'): m for m in tf.getmembers()}
                self.assertIn('etc/techo5-release', members)
                rel_txt = tf.extractfile(members['etc/techo5-release']).read().decode('utf-8').strip()
                self.assertTrue(rel_txt.startswith('techo5-brownie v0.0.0-test '), rel_txt)
                self.assertNotIn('usr/local/sbin/to-twrp', members)
                for expected in (
                    'bin/busybox.static',
                    'usr/local/bin/echod',
                    'etc/techo5/boot.sh',
                    'etc/inittab',
                    'lib/firmware/mediatek/mt7663_n9_v3.bin',
                    'lib/firmware/mediatek/mt7663pr2h.bin',
                    'lib/firmware/LICENCE.mediatek',
                    'usr/share/techo5/models/hey_echo.tflite',
                    'usr/share/licenses/techo5/NOTICE',
                ):
                    self.assertIn(expected, members, expected)
                with open(os.path.join(HERE, 'linux', 'rootfs-brownie618', 'etc', 'techo5', 'boot.sh'), 'rb') as f:
                    want_boot = f.read()
                self.assertEqual(tf.extractfile(members['etc/techo5/boot.sh']).read(), want_boot)


class Arm64Extras(unittest.TestCase):
    """AirPlay 2, Spotify Connect and Amazon's wake engine helpers in the arm64 images that carry them
    (ARM64_BOARDS 'parts'): all there with their licenses, and a build without one of them stops."""

    BOARDS = list(build.ARM64_BOARDS)
    FILES = {'airplay': ('usr/local/bin/techo5-shairport-sync', 'usr/local/bin/techo5-nqptp'),
             'spotify': ('usr/local/bin/techo5-librespot',),
             'wake': ('usr/local/lib/techo5/pryon_stream', 'usr/local/lib/techo5/vendorwake-exec'),
             'adopt': ('usr/local/sbin/techo5-vendor-wake-adopt',)}

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        # Nothing may be picked up from, or built in, a TECHO5 checkout beside this repository.
        os.environ['TECHO5'], old = os.path.join(self.d, 'no-techo5'), os.environ.get('TECHO5')
        self.addCleanup(lambda: os.environ.pop('TECHO5') if old is None else os.environ.__setitem__('TECHO5', old))

    def build(self, board, extras, daemon, inputs):
        out = os.path.join(self.d, board + '.tar.gz')
        build.main(['--board', board, '--daemon', daemon, '--release', 'v0.0.0-test', '--inputs', inputs,
                    '--out', out] + extra_args(extras))
        return out

    def test_the_image_carries_them(self):
        import tarfile
        self.assertEqual(build.ARM64_BOARDS['brownie618']['parts'], ('airplay', 'spotify', 'wake', 'adopt'))
        self.assertEqual(build.ARM64_BOARDS['churro']['parts'], ('airplay', 'spotify', 'wake', 'adopt'))
        for board in self.BOARDS:
            parts = build.ARM64_BOARDS[board]['parts']
            inputs, daemon = arm64_inputs(os.path.join(self.d, board), board)
            out = self.build(board, arm64_extra_files(self.d), daemon, inputs)
            with tarfile.open(out, 'r:gz') as tf:
                members = {m.name.rstrip('/'): m for m in tf}
                for p in [f for part in parts for f in self.FILES[part]]:
                    self.assertIn(p, members, board)
                    self.assertEqual(members[p].mode & 0o755, 0o755, p)
                    self.assertEqual((members[p].uid, members[p].gid), (0, 0), p)
                for p in ('usr/local/lib/techo5/vendorwake.wasm.gz', 'usr/local/lib/techo5/wasm_exec.js'):
                    self.assertEqual(p in members, 'wake' in parts, (board, p))
                for lic in ('shairport-sync', 'ffmpeg', 'nqptp', 'librespot'):
                    self.assertTrue(any(n.startswith('usr/share/licenses/%s/' % lic) for n in members), lic)
                # Nothing of Amazon's.
                self.assertFalse([n for n in members if 'libpryon' in n or n.startswith(('system/', 'vendor/'))])
                if 'adopt' not in parts:
                    self.assertNotIn('usr/local/bin/ubiblock', members)
                    continue
                # The adopt script is the UBI boards', not the Dot 2's (which reads its eMMC).
                with open(os.path.join(HERE, 'linux', 'rootfs-618ubi', 'usr', 'local', 'sbin',
                                       'techo5-vendor-wake-adopt'), 'rb') as f:
                    want = f.read()
                self.assertEqual(tf.extractfile(members['usr/local/sbin/techo5-vendor-wake-adopt']).read(), want)
                self.assertIn(b'system_a', want)
                # echod's ubiblock by its full path: mtd-utils' own asks to write, which 6.18 refuses there.
                self.assertIn(b'/usr/local/bin/ubiblock create "/dev/$vol"', want)
                self.assertNotIn(b'ubiblock --', want)
                self.assertTrue(members['usr/local/bin/ubiblock'].islnk())
                self.assertNotIn(b'mmcblk', want)

    def test_6_18_scripts_use_echods_ubiblock(self):
        # mtd-utils' ubiblock (--create, --remove) opens the volume for writing, which 6.18 refuses for Fire OS's.
        import re
        for board in ('rootfs-618ubi', 'rootfs-brownie618', 'rootfs-churro'):
            for top, _, files in os.walk(os.path.join(HERE, 'linux', board)):
                for n in files:
                    with open(os.path.join(top, n), 'rb') as f:
                        text = f.read().decode('utf-8', 'replace')
                    self.assertNotIn('ubiblock --', text, os.path.join(top, n))
                    self.assertIsNone(re.search(r'(?m)(^|[;&|]|then|&&)\s*ubiblock ', text), os.path.join(top, n))

    def test_a_missing_one_stops_the_build(self):
        for board in self.BOARDS:
            inputs, daemon = arm64_inputs(os.path.join(self.d, board), board)
            parts = build.ARM64_BOARDS[board]['parts']
            names = ['techo5-shairport-sync', 'techo5-nqptp', 'techo5-librespot']
            if 'wake' in parts:
                names += ['pryon_stream', 'vendorwake-exec', 'vendorwake.wasm.gz', 'wasm_exec.js']
            for name in names:
                extras = arm64_extra_files(tempfile.mkdtemp(dir=self.d))
                os.remove(extras[name])
                with self.assertRaises(SystemExit) as e:
                    self.build(board, extras, daemon, inputs)
                self.assertIn(name + ' is missing', str(e.exception.code), board)
                self.assertFalse(os.path.exists(os.path.join(self.d, board + '.tar.gz')))

    def test_a_program_of_the_wrong_kind_stops_the_build(self):
        inputs, daemon = arm64_inputs(os.path.join(self.d, 'x'), 'brownie618')
        for name, machine, want in (('techo5-shairport-sync', 40, '64-bit arm64'), ('techo5-nqptp', 40, '64-bit arm64'),
                                    # An arm64 sandbox launcher would be killed by its own seccomp filter.
                                    ('vendorwake-exec', 183, '32-bit ARM'), ('pryon_stream', 183, '32-bit ARM'),
                                    ('techo5-librespot', 183, '32-bit ARM')):
            extras = arm64_extra_files(tempfile.mkdtemp(dir=self.d))
            make_elf(extras[name], machine)
            with self.assertRaises(SystemExit) as e:
                self.build('brownie618', extras, daemon, inputs)
            self.assertIn('is not a %s program' % want, str(e.exception.code), name)

    def test_the_release_checks_the_echo_pop_for_them(self):
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        churro = rsrc[rsrc.index('--board churro --daemon'):rsrc.index('== delta packs')]
        for part in build.ARM64_BOARDS['churro']['parts']:
            for path in self.FILES[part]:
                self.assertRegex(churro, r"(^|['/])%s'" % re.escape(path.rsplit('/', 1)[1]), path)

    def test_the_release_checks_the_echo_dot_4_on_618_for_them(self):
        with open(os.path.join(HERE, 'release-dot.ps1'), encoding='utf-8') as f:
            rsrc = f.read()
        part = rsrc[rsrc.index('--board brownie618 --daemon'):rsrc.index('$rootfsLaser = Join-Path $out')]
        for p in build.ARM64_BOARDS['brownie618']['parts']:
            for path in self.FILES[p]:
                self.assertRegex(part, r"(^|['/])%s'" % re.escape(path.rsplit('/', 1)[1]), path)

    def test_the_echo_plus_has_its_own_parts(self):
        import tarfile
        self.assertEqual(build.ARM64_BOARDS['lidar']['parts'], ('airplay', 'spotify', 'wake'))
        # Its settings are on ext4, so e2fsck is in; it has no UBI. The versions are the other Dots'.
        dirs = dict(build.package_dirs('lidar'))
        self.assertNotIn('brownie', dirs)
        here = os.path.join(HERE, 'linux', 'packages-%s.txt')
        self.assertEqual(set(build.apk_list(here % 'lidar')),
                         {a for a in build.apk_list(here % 'rootfs') if a.startswith(build.CHURRO_SKIP)})
        inputs, daemon = arm64_inputs(os.path.join(self.d, 'lidar'), 'lidar')
        out = self.build('lidar', arm64_extra_files(self.d), daemon, inputs)
        with tarfile.open(out, 'r:gz') as tf:
            names = {m.name for m in tf}
            # Its own adopt script, which reads system_a only: system_b is TECHO5's.
            adopt = tf.extractfile('usr/local/sbin/techo5-vendor-wake-adopt').read().decode()
            self.assertEqual(tf.getmember('usr/local/sbin/techo5-vendor-wake-adopt').mode & 0o777, 0o755)
        self.assertIn('\nSYSTEMS="13" ', adopt)
        self.assertNotIn('usr/local/bin/ubiblock', names)
        for f in ('pryon_stream', 'vendorwake-exec', 'vendorwake.wasm.gz', 'wasm_exec.js'):
            self.assertIn('usr/local/lib/techo5/' + f, names)
        for f in ('techo5/radio/thread.gbl', 'techo5/security/baseline-lidar.json', 'licenses/linux/GPL-2.0',
                  'licenses/wireless-regdb/LICENSE', 'licenses/thread-rcp/newlib-COPYING.NEWLIB',
                  'licenses/thread-rcp/GCC-COPYING.RUNTIME'):
            self.assertIn('usr/share/' + f, names)
        extras = arm64_extra_files(self.d)
        os.remove(extras['lidar-ot-rcp.gbl'])
        with self.assertRaises(SystemExit) as e:
            self.build('lidar', extras, daemon, inputs)
        self.assertIn('Thread firmware', str(e.exception.code))

    def test_the_armv7_receivers_in_bin_are_not_taken(self):
        src = open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8').read()
        self.assertIn("a.shairport or j(REPO, 'bin', 'techo5-shairport-sync-arm64')", src)
        self.assertIn("a.nqptp or j(REPO, 'bin', 'techo5-nqptp-arm64')", src)


def make_elf(path, machine):
    hdr = bytearray(64)
    hdr[:4] = b'\x7fELF'
    hdr[4] = 2 if machine == 183 else 1
    hdr[5] = 1
    hdr[6] = 1
    hdr[18:20] = machine.to_bytes(2, 'little')
    with open(path, 'wb') as f:
        f.write(hdr)


def make_targz(path, files=()):
    import io
    import tarfile
    with tarfile.open(path, 'w:gz') as tf:
        for rel, data in files:
            ti = tarfile.TarInfo(rel)
            ti.size = len(data)
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))


def arm64_inputs(d, board):
    """Made-up aarch64 inputs under d for an arm64 board, and an arm64 daemon: (inputs, daemon)."""
    inputs = os.path.join(d, 'inputs-churro')
    os.makedirs(inputs)
    daemon = os.path.join(d, 'echod-arm64')
    busybox = os.path.join(inputs, 'busybox.static')
    make_elf(daemon, 183)
    with open(daemon, 'ab') as f:
        f.write(b'echod/cmd/internal/ubiblock')
    make_elf(busybox, 183)
    make_targz(os.path.join(inputs, 'alpine-minirootfs-3.24.2-aarch64.tar.gz'), [('etc/alpine-release', b'3.24.2\n')])
    for lst, sub in build.package_dirs(board):
        apkdir = os.path.join(inputs, sub)
        os.makedirs(apkdir, exist_ok=True)
        for apk in build.apk_list(os.path.join(HERE, 'linux', 'packages-%s.txt' % lst)):
            if lst != 'lidar' and apk.startswith(build.CHURRO_SKIP):
                continue
            extra = ()
            if apk.startswith('avahi-0.'):
                extra = (('etc/avahi/services/ssh.service', b'<service-group/>'),
                         ('etc/avahi/services/sftp-ssh.service', b'<service-group/>'))
            make_targz(os.path.join(apkdir, apk), extra)
    os.makedirs(os.path.join(inputs, 'firmware', 'mediatek'))
    for fw in ('mediatek/mt7663pr2h.bin', 'mediatek/mt7663_n9_v3.bin', 'LICENCE.mediatek'):
        with open(os.path.join(inputs, 'firmware', fw), 'wb') as f:
            f.write(b'fw')
    os.makedirs(os.path.join(inputs, 'models'))
    with open(os.path.join(inputs, 'models', 'hey_echo.tflite'), 'wb') as f:
        f.write(b'tflite')
    return inputs, daemon


def arm64_extra_files(d):
    """Made-up AirPlay 2, Spotify Connect and wake engine helpers under d, each of the right kind, by name."""
    out = {}
    for name, machine in (('techo5-shairport-sync', 183), ('techo5-nqptp', 183), ('techo5-librespot', 40),
                          ('pryon_stream', 40), ('vendorwake-exec', 40)):
        out[name] = os.path.join(d, name)
        make_elf(out[name], machine)
    for name in ('vendorwake.wasm.gz', 'wasm_exec.js', 'lidar-ot-rcp.gbl'):
        out[name] = os.path.join(d, name)
        with open(out[name], 'wb') as f:
            f.write(b'reader')
    return out


def extra_args(extras):
    return ['--shairport', extras['techo5-shairport-sync'], '--nqptp', extras['techo5-nqptp'],
            '--librespot', extras['techo5-librespot'], '--pryon-stream', extras['pryon_stream'],
            '--vendorwake-exec', extras['vendorwake-exec'], '--thread-firmware', extras['lidar-ot-rcp.gbl']]


def tiny_elf(needed=(), soname=None, interp=None):
    """A 32-bit little-endian ELF with just what elfdeps.py reads: PT_INTERP for a program, and a dynamic
    section with DT_NEEDED, DT_SONAME and DT_STRTAB, all inside one PT_LOAD at address 0."""
    import struct
    strtab = b'\0'
    offs = {}
    for n in list(needed) + ([soname] if soname else []) + ([interp] if interp else []):
        offs[n] = len(strtab)
        strtab += n.encode() + b'\0'
    nph = 3 if interp else 2
    str_off = 52 + 32 * nph
    dyn = [(1, offs[n]) for n in needed] + ([(14, offs[soname])] if soname else []) + [(5, str_off), (0, 0)]
    dyn_off = str_off + len(strtab)
    dyn_bytes = b''.join(struct.pack('<iI', t, v) for t, v in dyn)
    total = dyn_off + len(dyn_bytes)
    ph = struct.pack('<IIIIIIII', 1, 0, 0, 0, total, total, 5, 0x1000)
    ph += struct.pack('<IIIIIIII', 2, dyn_off, dyn_off, 0, len(dyn_bytes), len(dyn_bytes), 6, 4)
    if interp:
        ph += struct.pack('<IIIIIIII', 3, str_off + offs[interp], 0, 0, len(interp) + 1, len(interp) + 1, 4, 1)
    head = b'\x7fELF' + bytes([1, 1, 1]) + bytes(9)
    head += struct.pack('<HHIIIIIHHHHHH', 3 if soname else 2, 40, 1, 0, 52, 0, 0, 52, 32, nph, 40, 0, 0)
    return head + ph + strtab + dyn_bytes


class SmallerImage(unittest.TestCase):
    """What keeps the Echo Dot 5th gen's root filesystem small enough to update in place with Fire OS kept
    (#1073, techo5-dot#113): btbridge and ubiblock as hard links to echod, one busybox, and what nothing on
    the board uses left out, with the image read back to make sure nothing needed went with it."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def path(self, name, data=b''):
        p = os.path.join(self.d, name)
        with open(p, 'wb') as f:
            f.write(data)
        return p

    def members(self, tarball):
        import tarfile
        with tarfile.open(tarball, 'r:gz') as tf:
            return [(m.name, m) for m in tf]

    def test_a_hard_link_follows_its_file_and_takes_its_mode(self):
        import tarfile
        r = mkrootfs.Root()
        r.hardlink('/usr/local/bin/btbridge', '/usr/local/bin/echod')  # before the file: still written after it
        r.file('/usr/local/bin/echod', b'echod', 0o755)
        r.file('/etc/x', b'x')
        out = os.path.join(self.d, 'a.tar.gz')
        r.finish(out)
        got = self.members(out)
        names = [n for n, _ in got]
        self.assertLess(names.index('usr/local/bin/echod'), names.index('usr/local/bin/btbridge'))
        link = dict(got)['usr/local/bin/btbridge']
        self.assertEqual(link.type, tarfile.LNKTYPE)
        self.assertEqual(link.linkname, 'usr/local/bin/echod')
        self.assertEqual(link.mode & 0o7777, 0o755)
        self.assertEqual((link.uid, link.gid), (0, 0))

    def test_a_hard_link_to_nothing_stops_the_build(self):
        r = mkrootfs.Root()
        r.hardlink('/usr/local/bin/ubiblock', '/usr/local/bin/echod')
        with self.assertRaises(SystemExit) as e:
            r.finish(os.path.join(self.d, 'b.tar.gz'))
        self.assertIn('no such file in the image', str(e.exception.code))
        r = mkrootfs.Root()
        r.symlink('/usr/local/bin/echod', 'echod.real')
        r.hardlink('/usr/local/bin/ubiblock', '/usr/local/bin/echod')
        with self.assertRaises(SystemExit):
            r.finish(os.path.join(self.d, 'c.tar.gz'))

    def test_the_daemon_must_carry_the_programs_it_is_linked_as(self):
        both = self.path('echod', b'x echod/cmd/internal/btbridge y echod/cmd/internal/ubiblock -legacy-advertising')
        self.assertEqual(build.multicall_links(both, ['btbridge', 'ubiblock']),
                         ['--link', '/usr/local/bin/btbridge=/usr/local/bin/echod',
                          '--link', '/usr/local/bin/ubiblock=/usr/local/bin/echod'])
        old = self.path('echod-old', b'an echod from before the programs were folded in')
        with self.assertRaises(SystemExit) as e:
            build.multicall_links(old, ['btbridge'])
        self.assertIn('does not carry btbridge', str(e.exception.code))
        no_legacy = self.path('echod-nl', b'echod/cmd/internal/btbridge')
        with self.assertRaises(SystemExit):
            build.multicall_links(no_legacy, ['btbridge'])

    def test_which_boards_link_which_program(self):
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            src = f.read()
        # btbridge on the Dots that bridge /dev/stpbt, ubiblock on the Echo Dot 5th gen and the Dot 4 on 6.18 (not the Dot 4 on 4.9, whose
        # mtd-utils-ubi has its own), neither on the Echo Pop; the standalone ones are no longer added.
        self.assertIn("programs = ['btbridge'] + (['ubiblock'] if cannoli and not brownie else [])", src)
        self.assertNotIn("'=/usr/local/bin/btbridge'", src)
        self.assertNotIn("'=/usr/local/bin/ubiblock'", src)
        churro = src[src.index('def main_churro'):]
        self.assertIn("programs = ['ubiblock'] if 'adopt' in cfg['parts'] else []", churro)
        self.assertIn("'--link', '/bin/busybox=/bin/busybox.static'", churro)
        self.assertIn('drop_unused_args(a.board)', churro)

    def image(self, extra_args=(), programs=None, board='cannoli'):
        """A small image through mkrootfs.py's command line as build-dot-rootfs.py runs it: a base with
        Alpine's busybox, its applet symlinks, a program needing libraries, and files DROP_UNUSED leaves out."""
        import subprocess
        import sys
        import tarfile
        base = os.path.join(self.d, 'base.tar.gz')
        files = {
            'lib/ld-musl-armhf.so.1': tiny_elf(soname='libc.musl-armv7.so.1'),
            'bin/busybox': b'alpine busybox',
            'usr/sbin/avahi-daemon': tiny_elf(['libavahi-core.so.7', 'libc.musl-armv7.so.1'], interp='/lib/ld-musl-armhf.so.1'),
            'usr/lib/libavahi-core.so.7.1.0': tiny_elf(['libc.so'], soname='libavahi-core.so.7'),
            'usr/lib/libevent-2.1.so.7.0.2': tiny_elf(['libc.so'], soname='libevent-2.1.so.7'),
            'usr/lib/libavahi-libevent.so.1.0.0': tiny_elf(['libevent-2.1.so.7'], soname='libavahi-libevent.so.1'),
            'usr/lib/libz.so.1.4': tiny_elf(['libc.so'], soname='libz.so.1'),
            'usr/lib/libz.so.1.3.2': tiny_elf(['libc.so'], soname='libz.so.1'),
            'usr/lib/girepository-1.0/GLib-2.0.typelib': b'typelib',
            'usr/bin/gi-inspect-typelib': tiny_elf(['libgirepository-2.0.so.0'], interp='/lib/ld-musl-armhf.so.1'),
            'usr/lib/libgirepository-2.0.so.0.8800.4': tiny_elf(['libc.so'], soname='libgirepository-2.0.so.0'),
            'sbin/eapol_test': tiny_elf(['libc.musl-armv7.so.1'], interp='/lib/ld-musl-armhf.so.1'),
            'usr/bin/btmon': tiny_elf(['libc.musl-armv7.so.1'], interp='/lib/ld-musl-armhf.so.1'),
            'sbin/apk': tiny_elf(['libapk.so.3.0.0'], interp='/lib/ld-musl-armhf.so.1'),
            'usr/lib/libapk.so.3.0.0': tiny_elf(['libc.so'], soname='libapk.so.3.0.0'),
            'usr/share/apk/keys/a.rsa.pub': b'key',
            'lib/apk/db/installed': b'P:apk-tools',
            'sbin/mke2fs': tiny_elf(['libext2fs.so.2'], interp='/lib/ld-musl-armhf.so.1'),
            'etc/mke2fs.conf': b'[defaults]',
            'sbin/e2fsck': tiny_elf(['libext2fs.so.2', 'libcom_err.so.2'], interp='/lib/ld-musl-armhf.so.1'),
            'usr/lib/libext2fs.so.2.4': tiny_elf(['libcom_err.so.2'], soname='libext2fs.so.2'),
            'usr/lib/libcom_err.so.2.1': tiny_elf(['libc.so'], soname='libcom_err.so.2'),
        }
        links = {'lib/libc.musl-armv7.so.1': 'ld-musl-armhf.so.1', 'bin/sh': '/bin/busybox', 'bin/ls': '/bin/busybox',
                 'usr/lib/libavahi-core.so.7': 'libavahi-core.so.7.1.0', 'usr/lib/libz.so.1': 'libz.so.1.4',
                 'usr/lib/libevent-2.1.so.7': 'libevent-2.1.so.7.0.2',
                 'usr/lib/libavahi-libevent.so.1': 'libavahi-libevent.so.1.0.0',
                 'usr/lib/libgirepository-2.0.so.0': 'libgirepository-2.0.so.0.8800.4',
                 'sbin/mkfs.ext4': 'mke2fs', 'sbin/fsck.ext4': 'e2fsck',
                 'usr/lib/libext2fs.so.2': 'libext2fs.so.2.4', 'usr/lib/libcom_err.so.2': 'libcom_err.so.2.1'}
        import io
        with tarfile.open(base, 'w:gz') as t:
            for n, data in files.items():
                ti = tarfile.TarInfo('./' + n)
                ti.size, ti.mode = len(data), 0o755
                t.addfile(ti, io.BytesIO(data))
            for n, target in links.items():
                ti = tarfile.TarInfo('./' + n)
                ti.type, ti.linkname = tarfile.SYMTYPE, target
                t.addfile(ti)
        echod = self.path('echod', b'echod/cmd/internal/btbridge echod/cmd/internal/ubiblock -legacy-advertising')
        bbs = self.path('busybox.static', b'static busybox')
        out = os.path.join(self.d, 'rootfs.tar.gz')
        programs = ['btbridge', 'ubiblock'] if programs is None else programs
        cmd = [sys.executable, os.path.join(HERE, 'linux', 'mkrootfs.py'), '--rootfs', base,
               '--add', bbs + '=/bin/busybox.static', '--add', echod + '=/usr/local/bin/echod',
               '--link', '/bin/busybox=/bin/busybox.static'] + build.multicall_links(echod, programs) + \
            build.drop_unused_args(board) + list(extra_args) + ['--release', 'test', '-o', out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out

    def test_the_tree(self):
        import tarfile
        out = self.image()
        got = dict(self.members(out))
        for gone in ('sbin/eapol_test', 'usr/bin/btmon', 'usr/bin/gi-inspect-typelib',
                     'usr/lib/girepository-1.0/GLib-2.0.typelib', 'usr/lib/libgirepository-2.0.so.0.8800.4',
                     'usr/lib/libgirepository-2.0.so.0', 'usr/lib/libevent-2.1.so.7.0.2', 'usr/lib/libevent-2.1.so.7',
                     'usr/lib/libavahi-libevent.so.1.0.0', 'usr/lib/libz.so.1.3.2'):
            self.assertNotIn(gone, got)
        for kept in ('usr/sbin/avahi-daemon', 'usr/lib/libavahi-core.so.7.1.0', 'usr/lib/libz.so.1.4', 'bin/sh'):
            self.assertIn(kept, got)
        for name, target in (('usr/local/bin/btbridge', 'usr/local/bin/echod'),
                             ('usr/local/bin/ubiblock', 'usr/local/bin/echod'),
                             ('bin/busybox', 'bin/busybox.static')):
            self.assertEqual(got[name].type, tarfile.LNKTYPE, name)
            self.assertEqual(got[name].linkname, target, name)
        self.assertEqual(got['bin/ls'].linkname, '/bin/busybox')  # the applets reach the static busybox
        build.check_image(out, {'usr/local/bin/btbridge': 'usr/local/bin/echod',
                                'usr/local/bin/ubiblock': 'usr/local/bin/echod', 'bin/busybox': 'bin/busybox.static'}, 'cannoli')

    def test_no_board_has_apk_or_mke2fs_and_the_ext4_boards_keep_e2fsck(self):
        fsck = ('sbin/e2fsck', 'sbin/fsck.ext4', 'usr/lib/libext2fs.so.2.4', 'usr/lib/libext2fs.so.2',
                'usr/lib/libcom_err.so.2.1', 'usr/lib/libcom_err.so.2')
        for board, keeps in (('dot', True), ('donut', True), ('pascal', True), ('laser', True), ('cannoli', False), ('brownie', False)):
            out = self.image(board=board)
            got = dict(self.members(out))
            for gone in ('sbin/apk', 'usr/lib/libapk.so.3.0.0', 'usr/share/apk/keys/a.rsa.pub', 'sbin/mke2fs',
                         'sbin/mkfs.ext4', 'etc/mke2fs.conf'):
                self.assertNotIn(gone, got, board)
            self.assertIn('lib/apk/db/installed', got)
            for name in fsck:
                self.assertEqual(name in got, keeps, '%s on %s' % (name, board))
            build.check_image(out, {}, board)

    def test_only_the_arm64_images_keep_what_alpines_bluealsa_needs(self):
        for board in ('dot', 'donut', 'pascal', 'cannoli', 'brownie', 'laser'):
            self.assertIn('usr/lib/libspandsp.so*', build.drop_unused_args(board), board)
        for board in build.ARM64_BOARDS:
            self.assertNotIn('usr/lib/libspandsp.so*', build.drop_unused_args(board), board)
        # Alpine's bluealsa in an armv7 image would not start: the build stops.
        old = self.path('bluealsa', tiny_elf(['libspandsp.so.2'], interp='/lib/ld-musl-armhf.so.1'))
        out = self.image(['--add', old + '=/usr/bin/bluealsa'])
        with self.assertRaises(SystemExit) as e:
            build.check_image(out, {}, 'cannoli')
        self.assertIn('usr/bin/bluealsa needs libspandsp.so.2, which is not in the image', str(e.exception.code))

    def test_a_board_whose_boot_checks_ext4_keeps_e2fsck(self):
        # boot.sh sources lib/techo5-fsck.sh, which runs e2fsck.
        checks = set()
        for board, overlay in (('dot', 'rootfs'), ('donut', 'rootfs-donut'), ('cannoli', 'rootfs-cannoli'),
                               ('brownie', 'rootfs-brownie'), ('laser', 'rootfs-laser')):
            with open(os.path.join(HERE, 'linux', overlay, 'etc', 'techo5', 'boot.sh'), encoding='utf-8') as f:
                if 'techo5-fsck.sh' in f.read():
                    checks.add(board)
        self.assertEqual(checks, {'dot', 'donut'})
        self.assertFalse(checks & set(build.NO_EXT4_BOARDS))

    def test_the_check_stops_an_image_missing_what_a_program_needs(self):
        # A program still needing a library DROP_UNUSED leaves out: its DT_NEEDED is unmet, and it names it.
        prog = self.path('needs-libevent', tiny_elf(['libevent-2.1.so.7'], interp='/lib/ld-musl-armhf.so.1'))
        out = self.image(['--add', prog + '=/usr/bin/needs-libevent'])
        with self.assertRaises(SystemExit) as e:
            build.check_image(out, {}, 'cannoli')
        self.assertIn('usr/bin/needs-libevent needs libevent-2.1.so.7, which is not in the image', str(e.exception.code))
        self.assertIn('names libevent-2.1.so', str(e.exception.code))

    def test_the_check_stops_an_image_that_would_dlopen_what_is_left_out(self):
        conf = self.path('plugins.conf', b'load libnl-route-3.so.200\n')
        out = self.image(['--data', conf + '=/etc/plugins.conf'])
        with self.assertRaises(SystemExit) as e:
            build.check_image(out, {}, 'cannoli')
        self.assertIn('etc/plugins.conf names libnl-route-3.so', str(e.exception.code))

    def test_the_check_stops_an_image_whose_links_are_copies(self):
        out = self.image(programs=['btbridge'])
        with self.assertRaises(SystemExit) as e:
            build.check_image(out, {'usr/local/bin/ubiblock': 'usr/local/bin/echod'}, 'cannoli')
        self.assertIn('usr/local/bin/ubiblock is not a hard link to usr/local/bin/echod', str(e.exception.code))

    def test_every_drop_says_why(self):
        with open(os.path.join(HERE, 'linux', 'build-dot-rootfs.py'), encoding='utf-8') as f:
            src = f.read()
        table = src[src.index('DROP_UNUSED = ('):src.index('def drop_unused_args')]
        for pattern, sonames in build.DROP_UNUSED + build.DROP_NO_EXT4 + build.DROP_NO_MSBC:
            self.assertNotIn('..', pattern)
            self.assertFalse(pattern.startswith('/'), pattern)
            for so in sonames:
                self.assertTrue(so.endswith('.so'), so)
        # A comment above every group.
        self.assertGreaterEqual(table.count('    # '), 7)


class KernelBuilds(unittest.TestCase):
    """A kernel's version string names who built it and where, on every unit and in every release: each
    script that builds a kernel image has to set both, to fixed names."""

    # Builds the Image only for the modules' sake: no version string is in a module, and only they ship.
    ONLY_MODULES = ('build-bt-modules.sh',)

    def test_the_version_string_does_not_name_the_builder(self):
        seen = []
        for name in sorted(os.listdir(os.path.join(HERE, 'linux'))):
            if not name.endswith('.sh') or name in self.ONLY_MODULES:
                continue
            with open(os.path.join(HERE, 'linux', name), encoding='utf-8') as f:
                code = [line for line in f if not line.lstrip().startswith('#')]
            # A make line with an image among its targets.
            if not any(re.search(r'\b(make|mk) .*\s(z?Image(\.gz)?(-dtb)?)(\s|$)', line) for line in code):
                continue
            seen.append(name)
            for var in 'KBUILD_BUILD_USER', 'KBUILD_BUILD_HOST':
                self.assertTrue(any(re.search(r'\b%s=[a-z]' % var, line) for line in code),
                                '%s builds a kernel and does not set %s' % (name, var))
        for name in 'build-kernel.sh', 'build-kernel-61.sh', 'build-lidar.sh':
            self.assertIn(name, seen)


if __name__ == '__main__':
    unittest.main()
