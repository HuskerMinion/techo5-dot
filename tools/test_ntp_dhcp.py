#!/usr/bin/env python3
"""Offline tests for the Dots' time servers: the udhcpc script's option 42 handling (techo5-net), the
order ntpd's peers are asked in (etc/techo5/ntp.sh), and the event script's RAM files. No root, no network.

    python3 tools/test_ntp_dhcp.py
"""
import os
import re
import shutil
import signal
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, 'linux', 'rootfs')
NET = os.path.join(ROOT, 'usr', 'local', 'sbin', 'techo5-net')
NTP = os.path.join(ROOT, 'etc', 'techo5', 'ntp.sh')
EVENT = os.path.join(ROOT, 'etc', 'techo5', 'ntp-event.sh')


def lease_script():
    """The udhcpc script techo5-net writes, with its fixed /run/techo5 turned into $RUN."""
    with open(NET, encoding='utf-8') as f:
        src = f.read()
    m = re.search(r"cat > /run/techo5/udhcpc.sh.new <<'EOF'\n(.*?)\nEOF\n", src, re.S)
    return m.group(1).replace('/run/techo5', '$RUN')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = os.path.join(self.tmp.name, 'run')
        os.makedirs(self.run_dir)
        self.dhcp = os.path.join(self.run_dir, 'ntp-dhcp')
        self.own = os.path.join(self.tmp.name, 'ntp-server')

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, script, **env):
        e = dict(os.environ, RUN=self.run_dir, T5_RUN=self.run_dir, T5_NTP_OWN=self.own, **env)
        r = subprocess.run(['sh', '-c', script], env=e, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout


class EveryBoard(unittest.TestCase):
    def test_every_boot_script_uses_the_shared_time_servers(self):
        linux, seen = os.path.join(HERE, 'linux'), 0
        for d in sorted(os.listdir(linux)):
            path = os.path.join(linux, d, 'etc', 'techo5', 'boot.sh')
            if not d.startswith('rootfs') or not os.path.exists(path):
                continue
            with open(path, encoding='utf-8') as f:
                src = f.read()
            if 'ntpd -n -q' not in src:
                continue
            seen += 1
            for want in ('. /etc/techo5/ntp.sh', 'ntpd -n -q $(t5_ntp_peers)', 't5_ntp_keep'):
                self.assertIn(want, src, d)
            self.assertNotIn('-p time.cloudflare.com', src, d)
        self.assertGreaterEqual(seen, 6)


class LeaseScript(Base):
    def bound(self, ntpsrv, event='bound'):
        # ifconfig, route and the resolver are stubbed: only the option 42 part is under test.
        script = ('ifconfig() { :; }; route() { return 1; }; interface=wlan0 ip=198.51.100.5 subnet=255.255.255.0 '
                  'dns= router= ntpsrv="$NTPSRV"; ' + lease_script() + '\nset -- %s\n' % event)
        # The script is "case $1 in ..."; run it with the event as its argument.
        self.sh('f() { ' + script.split('\nset --')[0].replace('#!/bin/sh', '') + '\n}; f ' + event, NTPSRV=ntpsrv)

    def read(self):
        with open(self.dhcp) as f:
            return f.read().split()

    def test_keeps_dotted_addresses_only(self):
        self.bound('192.0.2.1 -q ntp.example 0.0.0.0 $(x) 198.51.100.7 2001:db8::1')
        self.assertEqual(self.read(), ['192.0.2.1', '198.51.100.7'])

    BAD = '0.0.0.0 224.0.0.1 255.255.255.255 127.0.0.1 256.1.1.1 01.2.3.4 1.2.3 0.1.2.3'

    def test_unusable_addresses_do_not_use_up_the_four(self):
        self.bound(self.BAD + ' 192.0.2.1 192.0.2.2 192.0.2.3 192.0.2.4 192.0.2.5')
        self.assertEqual(self.read(), ['192.0.2.1', '192.0.2.2', '192.0.2.3', '192.0.2.4'])

    def test_four_at_most(self):
        self.bound('192.0.2.1 192.0.2.2 192.0.2.3 192.0.2.4 192.0.2.5 192.0.2.6')
        self.assertEqual(self.read(), ['192.0.2.1', '192.0.2.2', '192.0.2.3', '192.0.2.4'])

    def test_unchanged_renew_leaves_the_file_alone(self):
        self.bound('192.0.2.1 192.0.2.2')
        os.utime(self.dhcp, (1, 1))
        self.bound('192.0.2.1 192.0.2.2', 'renew')
        self.assertEqual(os.stat(self.dhcp).st_mtime, 1)
        self.bound('192.0.2.1 192.0.2.3', 'renew')
        self.assertEqual(self.read(), ['192.0.2.1', '192.0.2.3'])

    def test_none_offered_removes_the_file(self):
        self.bound('192.0.2.1')
        self.bound('', 'renew')
        self.assertFalse(os.path.exists(self.dhcp))
        self.assertFalse(os.path.exists(self.dhcp + '.tmp'))


class Peers(Base):
    def peers(self):
        return self.sh('BB=; gw=198.51.100.1; . "%s"; t5_ntp_peers' % NTP).split()

    FALLBACK = ['-p', 'time.cloudflare.com', '-p', 'time.google.com', '-p', '0.pool.ntp.org',
                '-p', '1.pool.ntp.org', '-p', '198.51.100.1']

    def test_default(self):
        self.assertEqual(self.peers(), self.FALLBACK)

    def test_ip_rule(self):
        for ip, ok in [('192.0.2.1', True), ('10.0.0.1', True), ('223.255.255.254', True),
                       ('0.0.0.0', False), ('0.1.2.3', False), ('224.0.0.1', False),
                       ('255.255.255.255', False), ('127.0.0.1', False), ('256.1.1.1', False),
                       ('01.2.3.4', False), ('1.2.3', False), ('1.2.3.4.5', False), ('1.2..4', False),
                       ('', False), ('ntp.example', False)]:
            out = self.sh('BB=; . "%s"; t5_ntp_ip "%s" && echo ok || echo no' % (NTP, ip))
            self.assertEqual(out.strip(), 'ok' if ok else 'no', ip)

    def test_reader_drops_unusable_addresses_before_the_cap(self):
        with open(self.dhcp, 'w') as f:
            f.write('\n'.join(LeaseScript.BAD.split() + ['-q', '$(x)', '192.0.2.1', '192.0.2.2', '192.0.2.3',
                                                        '192.0.2.4', '192.0.2.5']) + '\n')
        self.assertEqual(self.peers(), ['-p', '192.0.2.1', '-p', '192.0.2.2', '-p', '192.0.2.3',
                                        '-p', '192.0.2.4'] + self.FALLBACK)

    def test_dhcp_before_the_internet(self):
        with open(self.dhcp, 'w') as f:
            f.write('192.0.2.1\n192.0.2.2\n')
        self.assertEqual(self.peers(), ['-p', '192.0.2.1', '-p', '192.0.2.2'] + self.FALLBACK)

    def test_page_server_wins_over_dhcp(self):
        with open(self.dhcp, 'w') as f:
            f.write('192.0.2.1\n')
        with open(self.own, 'w') as f:
            f.write('ntp.lan\n')
        self.assertEqual(self.peers(), ['-p', 'ntp.lan'] + self.FALLBACK)

    def test_file_is_filtered_and_capped_again(self):
        with open(self.dhcp, 'w') as f:
            f.write('192.0.2.1\n-q\n$(x)\n192.0.2.2\n192.0.2.3\n192.0.2.4\n192.0.2.5\n')
        got = self.peers()[:-len(self.FALLBACK)]
        # head -n 4 then only 0-9 and "." survive; whatever is left stays a plain word.
        self.assertTrue(all(re.fullmatch(r'[0-9.]*', w) for w in got[1::2]), got)
        self.assertLessEqual(len(got) // 2, 4)


class Keeper(Base):
    def test_restarts_ntpd_when_the_list_changes_and_not_when_a_server_is_set(self):
        stub = os.path.join(self.tmp.name, 'bin')
        os.makedirs(stub)
        log = os.path.join(self.tmp.name, 'starts')
        with open(os.path.join(stub, 'ntpd'), 'w') as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\nexec sleep 60\n' % log)
        os.chmod(os.path.join(stub, 'ntpd'), 0o755)
        driver = ('BB=; gw=; PATH="%s:$PATH"; . "%s"; t5_ntp_keep & k=$!; sleep 2; '
                  'echo 192.0.2.1 > "$T5_RUN/ntp-dhcp"; sleep 5; '
                  'echo ntp.lan > "$T5_NTP_OWN"; echo 192.0.2.9 > "$T5_RUN/ntp-dhcp"; sleep 3; '
                  'true') % (stub, NTP)
        # The keeper and the stub ntpds it starts run in a session of their own, and only that session's
        # process group is stopped afterward: nothing else on the machine is touched.
        e = dict(os.environ, T5_RUN=self.run_dir, T5_NTP_OWN=self.own, T5_NTP_POLL='1', T5_NTP_RESTART='1')
        p = subprocess.Popen(['sh', '-c', driver], env=e, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            p.wait(timeout=30)
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        with open(log) as f:
            starts = f.read().splitlines()
        self.assertEqual(len(starts), 2, starts)
        self.assertIn('-p 192.0.2.1 ', starts[1] + ' ')


    def test_a_page_file_of_blanks_still_follows_the_dhcp_list(self):
        # t5_ntp_peers ignores a server file holding only blanks, so the keeper must too, or a new DHCP list
        # would never reach ntpd
        stub = os.path.join(self.tmp.name, 'bin')
        os.makedirs(stub)
        log = os.path.join(self.tmp.name, 'starts')
        with open(os.path.join(stub, 'ntpd'), 'w') as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\nexec sleep 60\n' % log)
        os.chmod(os.path.join(stub, 'ntpd'), 0o755)
        with open(self.own, 'w') as f:
            f.write('   \n')
        driver = ('BB=; gw=; PATH="%s:$PATH"; . "%s"; t5_ntp_keep & k=$!; sleep 2; '
                  'echo 192.0.2.1 > "$T5_RUN/ntp-dhcp"; sleep 4; true') % (stub, NTP)
        e = dict(os.environ, T5_RUN=self.run_dir, T5_NTP_OWN=self.own, T5_NTP_POLL='1', T5_NTP_RESTART='1')
        p = subprocess.Popen(['sh', '-c', driver], env=e, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            p.wait(timeout=30)
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        with open(log) as f:
            starts = f.read().splitlines()
        self.assertEqual(len(starts), 2, starts)
        self.assertIn('-p 192.0.2.1 ', starts[1] + ' ')


class EventScript(Base):
    @staticmethod
    def slurp(p):
        with open(p) as f:
            return f.read()

    def run_event(self, ev, offset=None):
        with open(EVENT, encoding='utf-8') as f:
            text = f.read()
        text = text.replace('/bin/busybox.static hwclock -w -u', 'true').replace('/bin/busybox.static ', '').replace(
            '/run/techo5', self.run_dir)
        path = os.path.join(self.tmp.name, 'ev.sh')
        with open(path, 'w') as f:
            f.write(text)
        env = dict(os.environ)
        if offset is not None:
            env['offset'] = offset
        subprocess.run(['sh', path, ev], env=env, check=True)

    def test_sync_and_loss(self):
        ok, err = os.path.join(self.run_dir, 'ntp-ok'), os.path.join(self.run_dir, 'ntp-err')
        self.run_event('unsync')
        self.assertRegex(self.slurp(err), r'^\d+ lost\n$')
        self.run_event('periodic', '0.0123')
        self.assertRegex(self.slurp(ok), r'^\d+ 0\.0123\n$')
        self.assertFalse(os.path.exists(err))
        self.run_event('step')
        self.assertRegex(self.slurp(ok), r'^\d+ 0\n$')


if __name__ == '__main__':
    unittest.main()
