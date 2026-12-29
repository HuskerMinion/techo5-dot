"""push-cannoli-rootfs.py's script for the unit, run here on a store in a temporary folder."""
import importlib.util
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('push_cannoli_rootfs', os.environ.get(
    'PUSH_CANNOLI', os.path.join(HERE, 'linux', 'push-cannoli-rootfs.py')))
push = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(push)

FILES = ('sbin/init', 'bin/busybox.static', 'usr/local/bin/echod', 'etc/techo5/boot.sh', 'etc/inittab')

# A mount point cannot be removed, only emptied: rm and rmdir say so, as they do on the unit.
RM = '''#!/bin/sh
rc=0
for a in "$@"; do
	if grep -q " $a " "$MOUNTS"; then
		find "$a" -mindepth 1 -delete; echo "rm: can't remove '$a': Resource busy" >&2; rc=1
	fi
done
[ $rc = 0 ] || exit $rc
exec %s "$@"
'''
RMDIR = '''#!/bin/sh
if grep -q " $1 " "$MOUNTS"; then echo "rmdir: '$1': Resource busy" >&2; exit 1; fi
exec %s "$@"
'''


def rootfs(files=FILES, release='techo5-cannoli v9'):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as t:
        for name, data in [(f, b'new') for f in files] + [('etc/techo5-release', release.encode())]:
            m = tarfile.TarInfo(name)
            m.size = len(data)
            t.addfile(m, io.BytesIO(data))
    return out.getvalue()


@unittest.skipUnless(os.name == 'posix', "runs the unit's shell script")
class PushTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = os.path.join(self.tmp, 'data/techo5-store/techo5')
        self.mounts = os.path.join(self.tmp, 'mounts')
        self.booted = os.path.join(self.tmp, 'booted')
        os.makedirs(os.path.join(self.tmp, 'bin'))
        for name, text in (('rm', RM), ('rmdir', RMDIR)):
            p = os.path.join(self.tmp, 'bin', name)
            self.write(p, text % shutil.which(name))
            os.chmod(p, 0o755)
        self.write(self.mounts, 'ubi0:userdata /data ubifs rw 0 0\n')
        for x in 'ab':
            self.write(self.slot(x, 'old'), 'old')
            self.write(self.slot(x + '.state'), 'good\n')
        self.write(os.path.join(self.store, 'active'), 'b\n')

    def slot(self, *p):
        return os.path.join(self.store, 'slots', *p)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)

    def read(self, *p):
        with open(os.path.join(self.store, *p), encoding='utf-8') as f:
            return f.read().strip()

    def volumes(self, mounted='ab'):
        self.write(os.path.join(self.store, 'slot-volumes'), '')
        with open(self.mounts, 'a', encoding='utf-8') as f:
            for x in mounted:
                f.write('ubi0:system_%s %s ubifs rw 0 0\n' % (x, self.slot(x)))

    def run_push(self, tar=None, only=False, booted='b'):
        if booted:
            self.write(self.booted, booted)
        script = (push.INSTALL.replace('/data/techo5-store', os.path.join(self.tmp, 'data/techo5-store'))
                  .replace('/proc/mounts', self.mounts).replace('/run/techo5/slot', self.booted))
        env = dict(os.environ, MOUNTS=self.mounts, PATH=os.path.join(self.tmp, 'bin') + ':' + os.environ['PATH'])
        r = subprocess.run(['sh', '-c', script, 'sh', 'only' if only else ''], input=tar or rootfs(),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        return r.returncode, r.stdout.decode()

    def test_plain_folders(self):
        rc, out = self.run_push()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.read('active'), 'a')
        self.assertEqual(self.read('slots', 'a.state'), 'trial 2')
        self.assertFalse(os.path.exists(self.slot('a', 'old')))
        self.assertEqual(self.read('slots', 'b', 'old'), 'old')

    def test_a_slot_on_its_own_volume(self):
        # 2026-12-25: rm on the mounted slot emptied it and then stopped the install with "Resource busy".
        self.volumes()
        rc, out = self.run_push()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.read('active'), 'a')
        self.assertEqual(self.read('slots', 'a', 'etc', 'techo5-release'), 'techo5-cannoli v9')
        self.assertFalse(os.path.exists(self.slot('a', 'old')))
        self.assertEqual(self.read('slots', 'b', 'old'), 'old')

    def test_only_with_both_slots_on_volumes(self):
        self.volumes()
        rc, out = self.run_push(only=True, booted='')
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.read('active'), 'a')
        self.assertEqual(os.listdir(self.slot('b')), [])
        self.assertFalse(os.path.exists(self.slot('b.state')))

    def test_a_volume_that_is_not_mounted_changes_nothing(self):
        for only, mounted in ((False, 'b'), (True, 'a')):
            with self.subTest(only=only):
                self.setUp()
                self.volumes(mounted)
                rc, out = self.run_push(only=only, booted='' if only else 'b')
                self.assertEqual(rc, 1, out)
                self.assertIn('not mounted', out)
                self.assertEqual(self.read('active'), 'b')
                for x in 'ab':
                    self.assertEqual(self.read('slots', x, 'old'), 'old')
                    self.assertEqual(self.read('slots', x + '.state'), 'good')

    def test_a_broken_image_leaves_an_empty_slot_that_is_not_booted(self):
        self.volumes()
        for tar in (rootfs()[:60], rootfs(files=FILES[1:])):
            rc, out = self.run_push(tar)
            self.assertEqual(rc, 1, out)
            self.assertEqual(self.read('active'), 'b')
            self.assertEqual(os.listdir(self.slot('a')), [])
            self.assertFalse(os.path.exists(self.slot('a.state')))


if __name__ == '__main__':
    unittest.main()
