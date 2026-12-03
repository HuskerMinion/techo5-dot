"""Tests for the root filesystem's build (linux/mkrootfs.py, linux/build-dot-rootfs.py) and what goes in
it, with no inputs fetched. Run: python3 -m unittest tools/test_rootfs.py"""
import importlib.util
import os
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
        # Each list names each package once, and no package is in two lists.
        seen = {}
        lists = list(build.PACKAGE_DIRS)
        for ds in build.BOARD_PACKAGE_DIRS.values():
            lists += [d for d in ds if d not in lists]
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
        for board in ('rootfs', 'rootfs-donut', 'rootfs-cannoli'):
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


if __name__ == '__main__':
    unittest.main()
