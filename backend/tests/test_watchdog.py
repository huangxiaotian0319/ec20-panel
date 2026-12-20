"""Tests for the host watchdog (watchdog/watchdog.sh, watchdog-run.sh), run by the system's sh.

docker, date, ip, nft and the other host tools are replaced by stand-ins on PATH; the journal is the
real eventlog.py. Covers one modem (unchanged behaviour) and several modems (independent recovery).

Run: python3 backend/tests/test_watchdog.py     (EC20_TEST_SH=dash|bash|... to pick the shell; default sh)
"""
import json
import os
import pathlib
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

BACKEND = pathlib.Path(__file__).resolve().parent.parent
WATCHDOG = pathlib.Path(os.environ.get('EC20_WATCHDOG_SRC') or BACKEND.parent / 'watchdog')
T0 = 1800000000
CALL = 'Quectel/%s-0100000001!incoming-mobile!s!3!Up!Dial!PJSIP/1001,45!13900000001!!!3!12!PJSIP/1001-00000001!1800000000.1'
SIP = 'PJSIP/1001-00000001!from-lan!!1!Up!AppDial!(Outgoing Line)!1001!!!3!12!Quectel/x!1800000000.2'
RULES = {kind: 'iifname "wwan0" jump %s_ec20_block comment "!fw4"' % kind for kind in ('input', 'output', 'forward')}


class Gateway:
    """A scratch gateway: base directory, state directory, sysfs, stand-in tools, and the world they report."""

    def __init__(self, modems=None, legacy=False):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.base, self.run, self.sys, self.dev, self.bin = root / 'base', root / 'run', root / 'sys', root / 'dev', root / 'bin'
        for d in (self.base / 'data', self.sys / 'class/net', self.sys / 'bus/usb/devices', self.dev, self.bin):
            d.mkdir(parents=True)
        for name in ('watchdog.sh', 'watchdog-run.sh'):
            shutil.copy(WATCHDOG / name, self.base / name)
            (self.base / name).chmod(0o700)
        self.world = {'running': True, 'devices': {}, 'channels': [], 'nft': dict(RULES), 'cron': True}
        self.now = T0
        self.log = root / 'log'
        self.log.write_text('')
        self.tool('docker', '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, BACKEND / 'fixtures/fake_docker.py'))
        self.tool('date', '#!/bin/sh\nif [ "$#" = 1 ] && [ "$1" = +%s ]; then cat "$WD_NOW"; else exec /bin/date "$@"; fi\n')
        self.tool('logger', '#!/bin/sh\nexit 0\n')
        self.tool('ip', '#!/bin/sh\nprintf \'{"kind": "ip", "args": "%s"}\\n\' "$*" >> "$WD_LOG"\n')
        self.tool('pidof', '#!/bin/sh\nexit 0\n')
        self.tool('crontab', '#!/bin/sh\n[ "$WD_CRON" = 1 ] && echo "* * * * * /opt/x/watchdog-run.sh >/tmp/x 2>&1"\nexit 0\n')
        self.tool('nft', '#!/bin/sh\n# nft list chain inet fw4 <chain>\ncat "$WD_NFT/$5" 2>/dev/null\n')
        self.real_flock = shutil.which('flock') is not None
        if not self.real_flock:
            self.tool('flock', '#!/bin/sh\nexit 0\n')
        self.nft = root / 'nft'
        self.nft.mkdir()
        self.wwan('wwan0')
        if legacy:
            for n in (1, 2):   # -c follows the link: stands for the modem's ports of an installation older than 2.3
                (self.dev / ('ttyUSB%d' % n)).symlink_to('/dev/null')
        else:
            modems = modems or [('quectel0', '1-4', '模组 1')]
            (self.base / 'data/panel-modems.list').write_text(''.join('%s %s 2 1 %s\n' % m for m in modems))
            for _, usb, _ in modems:
                self.plug(usb)
        for name in ([m[0] for m in modems] if modems else ['quectel0']):
            self.world['devices'][name] = {}

    def tool(self, name, text):
        path = self.bin / name
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def plug(self, usb):
        for n in (1, 2, 3):
            (self.sys / 'bus/usb/devices' / ('%s:1.%d' % (usb, n)) / ('ttyUSB%d' % n)).mkdir(parents=True, exist_ok=True)

    def unplug(self, usb):
        for path in (self.sys / 'bus/usb/devices').glob(usb + ':*'):
            shutil.rmtree(path)

    def wwan(self, name, up=False):
        (self.sys / 'class/net' / name).mkdir(exist_ok=True)
        (self.sys / 'class/net' / name / 'flags').write_text('0x1003\n' if up else '0x1002\n')

    def tick(self, seconds=60, script='watchdog.sh'):
        """Run the watchdog once, `seconds` later than the last run. Returns what it was asked to do this time."""
        self.now += seconds
        (pathlib.Path(self.tmp.name) / 'world.json').write_text(json.dumps(self.world))
        (pathlib.Path(self.tmp.name) / 'now').write_text('%d\n' % self.now)
        for chain, text in self.world['nft'].items():
            (self.nft / chain).write_text(text + '\n')
            (self.nft / (chain + '_ec20_block')).write_text('jump reject_%s_ec20_block\n' % ('to' if chain == 'output' else 'from'))
        for name in ('reject_to_ec20_block', 'reject_from_ec20_block'):
            (self.nft / name).write_text('jump handle_reject\n')
        before = len(self.log.read_text().splitlines())
        root = self.tmp.name
        env = {'PATH': '%s:%s' % (self.bin, os.environ.get('PATH', '/usr/bin:/bin')), 'EC20_WATCHDOG_BASE': str(self.base), 'EC20_WATCHDOG_RUN': str(self.run),
               'EC20_WATCHDOG_SYS': str(self.sys), 'EC20_WATCHDOG_DEV': str(self.dev), 'WD_WORLD': root + '/world.json', 'WD_NOW': root + '/now',
               'WD_LOG': str(self.log), 'WD_DATA': str(self.base / 'data'), 'WD_BACKEND': str(BACKEND), 'WD_NFT': str(self.nft),
               'WD_CRON': '1' if self.world['cron'] else '0', 'HOME': root}
        done = subprocess.run([os.environ.get('EC20_TEST_SH', 'sh'), str(self.base / script)], env=env, capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise AssertionError('watchdog exited %d: %s' % (done.returncode, done.stderr[-2000:]))
        return [json.loads(line) for line in self.log.read_text().splitlines()[before:]]

    def status(self, dev='quectel0'):
        path = self.run / 'status' if dev == 'quectel0' else self.run / dev / 'status'
        return path.read_text().split(' ', 1)[1].strip() if path.exists() else None

    def incidents(self):
        c = sqlite3.connect(self.base / 'data/ec20-incidents.sqlite3')
        try:
            return c.execute('SELECT device,status,reason_code,checks FROM incidents ORDER BY rowid').fetchall()
        finally:
            c.close()

    def actions(self):
        c = sqlite3.connect(self.base / 'data/ec20-incidents.sqlite3')
        try:
            return c.execute('SELECT i.device,a.action,a.result FROM incident_actions a JOIN incidents i ON i.id=a.incident_id ORDER BY a.id').fetchall()
        finally:
            c.close()

    def close(self):
        self.tmp.cleanup()


def did(entries, kind):
    return [e for e in entries if e['kind'] == kind]


def commands(entries):
    return ([e['command'] for e in did(entries, 'cli')] + ['spare reboot ' + e['device'] for e in did(entries, 'reboot')]
            + ['docker restart ' + e['container'] for e in did(entries, 'restart')])


class WatchdogTests(unittest.TestCase):
    def gateway(self, *args, **kwargs):
        g = Gateway(*args, **kwargs)
        self.addCleanup(g.close)
        return g

    def test_one_modem_healthy(self):
        g = self.gateway()
        first = g.tick()
        self.assertEqual((g.status(), commands(first), did(first, 'notify')), ('healthy', [], []))
        self.assertEqual(did(first, 'ip'), [{'kind': 'ip', 'args': 'link set dev wwan0 down'}])
        # journal calls go to the journal of the image and, for the first modem, carry no modem option
        journal = did(first, 'journal')
        self.assertEqual((journal[0]['path'], journal[0]['args'][:3]), ('/opt/ec20-panel/eventlog.py', ['observe', 'healthy', '0']))
    def test_one_modem_escalation(self):
        g = self.gateway()
        g.world['devices']['quectel0'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        self.assertEqual([commands(g.tick()) for _ in range(2)], [[], []])
        third = g.tick()
        self.assertEqual(commands(third), ['quectel restart gracefully quectel0'])
        self.assertEqual([(n['id'], n['title']) for n in did(third, 'notify')], [('%d-outage' % g.now, 'EC20 模块异常')])
        self.assertEqual(g.status(), 'recovery-requested: channel (not yet verified)')
        self.assertEqual((g.base / 'data/watchdog-recoveries').read_text(), '%d channel\n' % g.now)
        # the next minutes: failures build up again, but nothing is done during the 10 minute cooldown
        waiting = [g.tick() for _ in range(4)]
        self.assertEqual(([commands(w) for w in waiting], [did(w, 'notify') for w in waiting], g.status()), ([[]] * 4, [[]] * 4, 'unhealthy: recovery cooldown'))
        self.assertEqual(commands(g.tick(360)), ['spare reboot quectel0'])
        self.assertEqual([commands(g.tick()) for _ in range(2)], [[], []])
        self.assertEqual(commands(g.tick(480)), ['docker restart asterisk-ec20-lan'])
        [g.tick() for _ in range(2)]
        limited = g.tick(480)
        self.assertEqual((commands(limited), [n['title'] for n in did(limited, 'notify')], g.status()), ([], ['EC20 需要人工检查'], 'unhealthy: recovery rate limit'))
        self.assertEqual(did(g.tick(), 'notify'), [])                                             # said once
        g.world['devices']['quectel0'] = {}
        back = g.tick()
        self.assertEqual(([n['title'] for n in did(back, 'notify')], g.status(), (g.run / 'stage').exists(), (g.run / 'alarm').exists()), (['EC20 已恢复'], 'healthy', False, False))
        self.assertEqual(g.incidents(), [('quectel0', 'recovered', 'channel_disconnected', 5)])
        self.assertEqual([a[1] for a in g.actions() if a[1] in ('channel', 'modem', 'container', 'rate_limit', 'recovered')], ['channel', 'modem', 'container', 'rate_limit', 'recovered'])

    def test_activity_is_never_interrupted(self):
        g = self.gateway()
        g.world['devices']['quectel0'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        g.world['channels'] = [SIP]                       # exactly one channel: "1 active channel"
        runs = [g.tick() for _ in range(5)]
        self.assertEqual(([commands(r) for r in runs], [did(r, 'notify') for r in runs], g.status()), ([[]] * 5, [[]] * 5, 'busy-or-unknown: recovery deferred'))
        g.world['channels'] = []
        g.world['devices']['quectel0']['tasks'] = 1       # an SMS is being sent
        self.assertEqual((commands(g.tick()), g.status()), ([], 'busy-or-unknown: recovery deferred'))
        # state cannot be read at all: no recovery, an alarm after three checks
        g.world['cli_ok'] = False
        runs = [g.tick() for _ in range(4)]
        self.assertEqual(([commands(r) for r in runs], [[n['body'][:12] for n in did(r, 'notify')] for r in runs], g.status()),
                         ([[]] * 4, [[], [], ['连续无法读取完整通道状态'], []], 'unknown: recovery deferred'))

    def test_usb_missing_and_stopped_container(self):
        g = self.gateway()
        g.world['devices']['quectel0'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        g.unplug('1-4')
        runs = [g.tick() for _ in range(4)]
        self.assertEqual(([commands(r) for r in runs], len(did(runs[2], 'notify')), g.status()), ([[]] * 4, 1, 'USB missing: physical intervention required'))
        self.assertEqual(g.incidents()[0][2], 'usb_missing')
        h = self.gateway()
        h.world['running'] = False
        runs = [h.tick() for _ in range(4)]
        self.assertEqual(([commands(r) for r in runs], [len(did(r, 'notify')) for r in runs], h.status()), ([[]] * 4, [0, 0, 1, 0], 'container-stopped: manual intervention required'))
        self.assertEqual(({e['how'] for r in runs for e in did(r, 'via')}, h.incidents()[0][2]), ({'run'}, 'service_unavailable'))

    def test_before_2_3_without_modem_list(self):
        g = self.gateway(legacy=True)
        self.assertEqual((commands(g.tick()), g.status()), ([], 'healthy'))
        g.world['devices']['quectel0'] = {'state': 'GSM not registered', 'voice': 'Yes', 'sms': 'Yes'}
        runs = [g.tick() for _ in range(3)]
        self.assertEqual(commands(runs[2]), ['quectel restart gracefully quectel0'])
        self.assertEqual([j['args'][:1] for r in runs for j in did(r, 'journal')][0], ['observe'])
        self.assertFalse([j for r in runs for j in did(r, 'journal') if '--device' in j['args']])
        (g.dev / 'ttyUSB2').unlink()
        later = [g.tick(), g.tick(), g.tick(600)]         # three failures again, the cooldown is over: still nothing without the port
        self.assertEqual(([commands(r) for r in later], g.status()), ([[]] * 3, 'USB missing: physical intervention required'))

    def test_two_modems_recover_independently(self):
        g = self.gateway([('quectel0', '1-4', '模组 1'), ('quectel1', '1-5', '副卡')])
        g.world['devices']['quectel1'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        g.world['devices']['quectel0'] = {'state': 'Active', 'calls': 1}
        g.world['channels'] = [CALL % 'quectel0', SIP]     # a call on the first modem the whole time
        runs = [g.tick() for _ in range(3)]
        self.assertEqual([commands(r) for r in runs], [[], [], ['quectel restart gracefully quectel1']])
        self.assertEqual([(n['id'], n['title']) for n in did(runs[2], 'notify')], [('%d-quectel1-outage' % g.now, 'EC20 模块异常（副卡）')])
        self.assertEqual((g.status(), g.status('quectel1')), ('busy-or-unknown: recovery deferred', 'recovery-requested: channel (not yet verified)'))
        self.assertEqual(((g.base / 'data/watchdog-recoveries-quectel1').read_text(), (g.base / 'data/watchdog-recoveries').exists()), ('%d channel\n' % g.now, False))
        self.assertTrue([j for j in did(runs[0], 'journal') if j['args'][:3] == ['observe', '--device', 'quectel1']])
        self.assertEqual([commands(g.tick()), commands(g.tick()), commands(g.tick(480))], [[], [], ['spare reboot quectel1']])
        # the last stage restarts the service for everyone: not while the other modem is in a call
        self.assertEqual([commands(g.tick()), commands(g.tick())], [[], []])
        held = g.tick(480)
        self.assertEqual((commands(held), g.status('quectel1')), ([], 'busy-or-unknown: recovery deferred'))
        g.world['devices']['quectel0'] = {}
        g.world['channels'] = []
        g.world['devices']['quectel0']['tasks'] = 1        # ... nor while it sends an SMS
        self.assertEqual(commands(g.tick()), [])
        g.world['devices']['quectel0'] = {'state': 'SMS'}
        self.assertEqual(commands(g.tick()), [])
        g.world['devices']['quectel0'] = {}
        self.assertEqual(commands(g.tick()), ['docker restart asterisk-ec20-lan'])
        g.world['devices']['quectel1'] = {}
        back = g.tick()
        self.assertEqual([(n['id'][-19:], n['title']) for n in did(back, 'notify')], [('-quectel1-recovered', 'EC20 已恢复（副卡）')])
        self.assertEqual(g.incidents(), [('quectel1', 'recovered', 'channel_disconnected', 6)])
        self.assertIn(('quectel1', 'deferred', 'waiting'), g.actions())
        # everything that was ever sent to the driver named the second modem
        sent = [c for e in [json.loads(line) for line in g.log.read_text().splitlines()] for c in commands([e])]
        self.assertEqual(sent, ['quectel restart gracefully quectel1', 'spare reboot quectel1', 'docker restart asterisk-ec20-lan'])

    def test_two_modems_own_activity_and_unknown(self):
        g = self.gateway([('quectel0', '1-4', '模组 1'), ('quectel1', '1-5', '')])
        g.world['devices']['quectel1'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        g.world['channels'] = [CALL % 'quectel1']          # the channel belongs to the failing modem itself
        runs = [g.tick() for _ in range(4)]
        self.assertEqual(([commands(r) for r in runs], g.status('quectel1'), g.status()), ([[]] * 4, 'busy-or-unknown: recovery deferred', 'healthy'))
        # a modem the driver does not know (removed in the panel a moment ago): no action, alarm names it by id
        g.world['channels'] = []
        del g.world['devices']['quectel1']
        runs = [g.tick() for _ in range(3)]
        self.assertEqual(([commands(r) for r in runs], [n['title'] for n in did(runs[2], 'notify')], g.status('quectel1')), ([[]] * 3, ['EC20 模块异常（quectel1）'], 'unknown: recovery deferred'))

    def test_invalid_channel_ownership_never_triggers_repair(self):
        g = self.gateway([('quectel0', '1-4', ''), ('quectel1', '1-5', '')])
        g.world['devices']['quectel1'] = {'state': 'Not connected'}
        for channels in (['No such command'], [SIP, ''], [SIP, SIP]):
            g.world['channels'] = channels
            self.assertEqual((commands(g.tick()), g.status('quectel1')), ([], 'unknown: recovery deferred'))
        g.world['channels'] = []
        g.world['devices']['quectel1'] = {'state': 'Unknown'}
        self.assertEqual((commands(g.tick()), g.status('quectel1')), ([], 'unknown: recovery deferred'))
        g.world['devices']['quectel1'] = {'state': 'SMS'}
        self.assertEqual((commands(g.tick()), g.status('quectel1')), ([], 'busy-or-unknown: recovery deferred'))

    def test_incomplete_or_conflicting_device_state_never_triggers_repair(self):
        g = self.gateway()
        for fields in ({'voice': ''}, {'sms': '?'}, {'tasks': '0:1'}, {'calls': '0\nCalls/Channels : '}):
            g.world['devices']['quectel0'] = {'state': 'Not connected', **fields}
            self.assertEqual((commands(g.tick()), g.status()), ([], 'unknown: recovery deferred'), fields)

    def test_empty_registry_is_not_a_legacy_gateway(self):
        g = self.gateway()
        (g.base / 'data/panel-modems.list').write_text('')
        self.assertEqual((commands(g.tick()), g.status()), ([], None))

    def test_spare_port_failure_does_not_use_driver_for_at(self):
        g = self.gateway()
        g.world['devices']['quectel0'] = {'state': 'Not connected', 'spare': False}
        for _ in range(5):
            g.tick()
        self.assertEqual(commands(g.tick(480)), ['spare reboot quectel0'])
        self.assertEqual(g.status(), 'unhealthy: modem reboot not confirmed')

    def test_two_modems_container_stopped(self):
        g = self.gateway([('quectel0', '1-4', '模组 1'), ('quectel1', '1-5', '副卡')])
        g.world['running'] = False
        runs = [g.tick() for _ in range(3)]
        self.assertEqual(([len(did(r, 'notify')) for r in runs], did(runs[2], 'notify')[0]['title'], g.status(), g.status('quectel1')),
                         ([0, 0, 1], 'EC20 模块异常', 'container-stopped: manual intervention required', 'container-stopped: manual intervention required'))

    def test_repair_lock_and_disable_switch(self):
        g = self.gateway()
        g.world['devices']['quectel0'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        (g.base / 'watchdog.disabled').write_text('')
        self.assertEqual((g.tick(), g.status()), ([], None))
        (g.base / 'watchdog.disabled').unlink()
        if g.real_flock:
            import fcntl
            with open(g.base / 'data/ec20-repair.lock', 'a') as lock:       # a repair started in the panel holds this lock
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual((g.tick(), g.status()), ([], None))
        self.assertEqual(g.tick()[0], {'kind': 'ip', 'args': 'link set dev wwan0 down'})

    def test_host_health_report(self):
        g = self.gateway([('quectel0', '1-4', '模组 1'), ('quectel1', '1-5', '副卡')])
        g.world['devices']['quectel1'] = {'state': 'Not connected', 'voice': 'No', 'sms': 'No'}
        g.tick(script='watchdog-run.sh')
        health = json.loads((g.base / 'data/watchdog-host-health.json').read_text())
        self.assertEqual({k: health[k] for k in ('wwan_present', 'wwan_up', 'firewall_blocked', 'cron_enabled', 'enabled', 'watchdog_state')},
                         {'wwan_present': 1, 'wwan_up': 0, 'firewall_blocked': 1, 'cron_enabled': 1, 'enabled': 1, 'watchdog_state': 'healthy'})
        self.assertEqual(health['modems'], {'quectel0': {'state': 'healthy', 'checked_at': g.now}, 'quectel1': {'state': 'unhealthy:', 'checked_at': g.now}})
        # the second modem brings wwan1: it is taken down, and the report says the firewall does not cover it
        g.wwan('wwan1', up=True)
        entries = g.tick(script='watchdog-run.sh')
        health = json.loads((g.base / 'data/watchdog-host-health.json').read_text())
        self.assertEqual(sorted(e['args'] for e in did(entries, 'ip')), ['link set dev wwan0 down', 'link set dev wwan1 down'])
        self.assertEqual((health['wwan_up'], health['firewall_blocked']), (1, 0))
        g.wwan('wwan1')
        g.world['nft'] = {kind: 'iifname "wwan*" jump %s_ec20_block' % kind for kind in RULES}
        g.tick(script='watchdog-run.sh')
        health = json.loads((g.base / 'data/watchdog-host-health.json').read_text())
        self.assertEqual((health['wwan_up'], health['firewall_blocked']), (0, 1))
        g.world['nft'] = {**RULES, 'forward': 'iifname { "wwan0", "wwan1" } jump forward_ec20_block', 'input': 'iifname { "wwan0", "wwan1" } jump input_ec20_block',
                          'output': 'oifname { "wwan0", "wwan1" } jump output_ec20_block'}
        g.tick(script='watchdog-run.sh')
        self.assertEqual(json.loads((g.base / 'data/watchdog-host-health.json').read_text())['firewall_blocked'], 1)
        g.world['cron'] = False
        (g.base / 'watchdog.disabled').write_text('')
        g.tick(script='watchdog-run.sh')
        health = json.loads((g.base / 'data/watchdog-host-health.json').read_text())
        self.assertEqual((health['cron_enabled'], health['enabled']), (0, 0))
        # an installation from before 2.3: no modem list, the summary fields are all there is
        old = self.gateway(legacy=True)
        old.tick(script='watchdog-run.sh')
        health = json.loads((old.base / 'data/watchdog-host-health.json').read_text())
        self.assertEqual((health['watchdog_state'], health['watchdog_checked_at'], health['modems'], health['firewall_blocked']), ('healthy', old.now, {}, 1))


if __name__ == '__main__':
    unittest.main()
