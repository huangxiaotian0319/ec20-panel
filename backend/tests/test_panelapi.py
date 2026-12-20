"""Tests for panelapi: CLI parsers, availability math, sessions, throttle, HTTP API.

Run: python3 backend/tests/test_panelapi.py
"""
import base64
import http.client
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
FIXTURES = BACKEND / 'fixtures'
sys.path.insert(0, str(FIXTURES))

import panelapi
import server
import sms
import diagnostics
import eventlog
import modems
import fakeusb

PASSWORD = 'correct-horse-battery'
D0 = 1795363200  # 2026-11-23 00:00:00 +08:00


def fixture(name):
    return (FIXTURES / name).read_text()


class FakeCLI:
    """Stands in for `asterisk -rx`: fixture text per command, records every call."""

    RESPONSES = {
        'quectel show device state quectel0': 'device-state.txt',
        'pjsip show endpoints': 'endpoints-registered.txt',
        'core show channels concise': 'channels-concise-call.txt',
        'core show channels count': '0 active channels\n',
        'pjsip show contacts': '',
        'core show version': 'version.txt',
        'core show uptime seconds': 'uptime.txt',
    }

    def __init__(self):
        self.commands = []
        self.overrides = {}

    def __call__(self, command):
        self.commands.append(command)
        if command in self.overrides:
            return self.overrides[command]
        value = self.RESPONSES.get(command, '')
        return fixture(value) if value.endswith('.txt') else value


class Client:
    """Minimal HTTP client: full control over headers, cookie and CSRF token."""

    def __init__(self, port):
        self.port = port
        self.cookie = ''
        self.csrf = ''

    def call(self, method, path, payload=None, headers=None, auth=True, csrf=True):
        h = dict(headers or {})
        data = None
        if payload is not None:
            if isinstance(payload, (dict, list)):
                data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            elif isinstance(payload, str):
                data = payload.encode('utf-8')
            else:
                data = payload
            h.setdefault('Content-Type', 'application/json')
        if auth and self.cookie:
            h.setdefault('Cookie', self.cookie)
        if csrf and self.csrf:
            h.setdefault('X-CSRF-Token', self.csrf)
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            conn.request(method, path, body=data, headers=h)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def call_json(self, method, path, payload=None, **kw):
        status, headers, raw = self.call(method, path, payload, **kw)
        return status, headers, json.loads(raw)

    def login(self, password=PASSWORD, username='admin', remember=False, headers=None):
        payload = {'username': username, 'password': password}
        if remember:
            payload['remember'] = True
        status, hdrs, raw = self.call('POST', '/api/login', payload, headers=headers, auth=False, csrf=False)
        if status == 200:
            body = json.loads(raw)
            self.csrf = body.get('csrf', '')
            self.cookie = hdrs.get('set-cookie', '').split(';', 1)[0]
        return status, hdrs, raw


class ParserTests(unittest.TestCase):
    def test_parse_device(self):
        d = panelapi.parse_device(fixture('device-state.txt'))
        self.assertEqual(d['state'], 'Free')
        self.assertEqual(d['model'], 'EC20F')
        self.assertTrue(d['registered'])
        self.assertFalse(d['roaming'])
        self.assertEqual(d['signal'], {'rssi': 25, 'dbm': -63, 'level': 4})
        self.assertEqual(d['provider'], 'CHINA MOBILE')
        self.assertIsNone(d['subscriber_number'])
        self.assertTrue(d['voice'])
        self.assertTrue(d['sms'])
        self.assertEqual(d['tasks'], 0)
        self.assertEqual(d['calls']['total'], 0)
        self.assertEqual(d['audio_port'], '/dev/ttyUSB1')
        self.assertEqual(d['imei'], '860000000000001')
        with self.assertRaises(RuntimeError):
            panelapi.parse_device('')

    def test_parse_signal(self):
        p = panelapi.parse_signal
        self.assertEqual(p('99, unknown or unmeasurable'), {'rssi': None, 'dbm': None, 'level': 0})
        self.assertEqual(p('0, <= -113 dBm'), {'rssi': 0, 'dbm': -113, 'level': 0})
        self.assertEqual(p('31, >= -51 dBm'), {'rssi': 31, 'dbm': -51, 'level': 4})
        self.assertEqual(p('10'), {'rssi': 10, 'dbm': -93, 'level': 2})
        self.assertEqual(p(None), {'rssi': None, 'dbm': None, 'level': 0})

    def test_parse_endpoints_idle(self):
        e = panelapi.parse_endpoints(fixture('endpoints-idle.txt'))
        self.assertEqual(set(e), {'1001', '1002', '1003', '1465'})
        for endpoint in e.values():
            self.assertEqual(endpoint['state'], 'Unavailable')
            self.assertEqual(endpoint['channels'], 0)
            self.assertEqual(endpoint['contacts'], [])

    def test_parse_endpoints_registered(self):
        e = panelapi.parse_endpoints(fixture('endpoints-registered.txt'))
        self.assertEqual(e['1001']['state'], 'Not in use')
        self.assertEqual(len(e['1001']['contacts']), 1)
        c1 = e['1001']['contacts'][0]
        self.assertEqual(c1['address'], '192.168.1.25:5060')
        self.assertEqual(c1['status'], 'NonQual')
        self.assertIsNone(c1['rtt_ms'])
        self.assertEqual(e['1002']['state'], 'In use')
        self.assertEqual(e['1002']['channels'], 1)
        c2 = e['1002']['contacts'][0]
        self.assertEqual(c2['address'], '[240e:3b7:1234::25]:38123')
        self.assertEqual(c2['status'], 'Avail')
        self.assertEqual(c2['rtt_ms'], 23.5)
        self.assertEqual(e['1003']['contacts'], [])
        self.assertEqual(e['1465']['contacts'], [])

    def test_parse_channels(self):
        self.assertEqual(panelapi.parse_channels(''), [])
        self.assertEqual(panelapi.parse_channels(fixture('channels-idle.txt')), [])
        calls = panelapi.parse_channels(fixture('channels-concise-call.txt'))
        self.assertEqual(len(calls), 2)
        first, second = calls
        self.assertEqual(first['kind'], 'sip')
        self.assertEqual(first['extension'], '1002')
        self.assertEqual(first['exten'], '10086')
        self.assertEqual(first['state'], 'Up')
        self.assertEqual(first['state_label'], '通话中')
        self.assertEqual(first['application'], 'Dial')
        self.assertEqual(first['data'], 'Quectel/quectel0/10086,60')
        self.assertEqual(first['caller_id'], '1002')
        self.assertEqual(first['duration_seconds'], 35)
        self.assertEqual(second['kind'], 'mobile')
        self.assertIsNone(second['extension'])
        self.assertEqual(second['caller_id'], '10086')
        # A '!' inside the data field still yields the right caller/duration and joined data.
        tricky = ('PJSIP/1002-00000012!from-lan!10086!1!Up!Dial!'
                  'Quectel/quectel0/10086!MORE!1002!!!3!35!'
                  '6f1c2a44-0d3b-4c58-9a51-2f3c5b7d9e10!1795400000.18')
        calls = panelapi.parse_channels(tricky)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['caller_id'], '1002')
        self.assertEqual(calls[0]['duration_seconds'], 35)
        self.assertEqual(calls[0]['data'], 'Quectel/quectel0/10086!MORE')

    def test_canon(self):
        c = panelapi.canon
        self.assertEqual(c('+8613800138000'), '13800138000')
        self.assertEqual(c('008613800138000'), '13800138000')
        self.assertEqual(c('8613800138000'), '13800138000')
        self.assertEqual(c('8610086'), '8610086')
        self.assertEqual(c('10086'), '10086')
        self.assertEqual(c('+447700900123'), '+447700900123')


class AvailabilityTests(unittest.TestCase):
    def test_compute_availability(self):
        intervals = [(D0 - 86400 + 36000, D0 - 86400 + 39600),
                     (D0 + 3600, D0 + 7200), (D0 + 5400, D0 + 10800),
                     (D0 - 5 * 86400, D0 - 5 * 86400 + 100)]
        r = panelapi.compute_availability(intervals, D0 - 2 * 86400 + 21600, D0 + 43200, 4)
        days = r['days']
        self.assertEqual([d['date'] for d in days],
                         ['2026-11-20', '2026-11-21', '2026-11-22', '2026-11-23'])
        self.assertEqual((days[0]['covered_seconds'], days[0]['downtime_seconds'],
                          days[0]['incidents'], days[0]['ratio']), (0, 0, 0, None))
        self.assertEqual((days[1]['covered_seconds'], days[1]['downtime_seconds'],
                          days[1]['incidents'], days[1]['ratio']), (64800, 0, 0, 1.0))
        self.assertEqual((days[2]['covered_seconds'], days[2]['downtime_seconds'],
                          days[2]['incidents'], days[2]['ratio']), (86400, 3600, 1, 0.95833))
        self.assertEqual((days[3]['covered_seconds'], days[3]['downtime_seconds'],
                          days[3]['incidents'], days[3]['ratio']), (43200, 7200, 2, 0.83333))
        self.assertEqual(r['covered_seconds'], 194400)
        self.assertEqual(r['downtime_seconds'], 10800)
        self.assertEqual(r['ratio'], 0.94444)
        self.assertEqual(r['since'], D0 - 2 * 86400 + 21600)

        r = panelapi.compute_availability([(D0 - 3600, D0 + 1800)], D0 - 86400, D0 + 43200, 2)
        days = r['days']
        self.assertEqual([d['date'] for d in days], ['2026-11-22', '2026-11-23'])
        self.assertEqual((days[0]['covered_seconds'], days[0]['downtime_seconds'],
                          days[0]['incidents'], days[0]['ratio']), (86400, 3600, 1, 0.95833))
        self.assertEqual((days[1]['covered_seconds'], days[1]['downtime_seconds'],
                          days[1]['incidents'], days[1]['ratio']), (43200, 1800, 0, 0.95833))
        self.assertEqual(r['ratio'], 0.95833)

        r = panelapi.compute_availability([], None, D0 + 43200, 2)
        for day in r['days']:
            self.assertIsNone(day['ratio'])
        self.assertIsNone(r['ratio'])

    def test_availability_db(self):
        with tempfile.TemporaryDirectory() as d:
            eventlog.DATA = pathlib.Path(d)
            panelapi.configure(eventlog=eventlog)
            t0 = D0 + 3600
            eventlog.observe('unhealthy', 1, {'state': 'Not connected'}, t0)
            r = panelapi.availability(days=1, now=t0 + 600)
            day = r['days'][0]
            self.assertEqual((day['covered_seconds'], day['downtime_seconds'], day['ratio']),
                             (600, 600, 0.0))
            eventlog.observe('healthy', 0, {'state': 'Free'}, t0 + 300)
            r = panelapi.availability(days=1, now=t0 + 600)
            day = r['days'][0]
            self.assertEqual((day['downtime_seconds'], day['ratio']), (300, 0.5))
            with self.assertRaises(ValueError):
                panelapi.availability(days=0, now=t0 + 600)
            with self.assertRaises(ValueError):
                panelapi.availability(days=91, now=t0 + 600)


class SessionTests(unittest.TestCase):
    def test_session_lifecycle(self):
        t0 = 1_700_000_000.0
        s = panelapi.Sessions()
        token, session = s.create(now=t0)
        self.assertEqual(s.get(token, now=t0)['csrf'], session['csrf'])
        self.assertIsNone(s.get('no-such-token', now=t0))
        self.assertIsNone(s.get('', now=t0))
        # Not-remember sessions expire after 12 h without activity.
        self.assertIsNone(s.get(token, now=t0 + 12 * 3600 + 1))
        # Remember sessions live 7 days idle / 30 days absolute.
        s2 = panelapi.Sessions()
        rtok, _ = s2.create(remember=True, now=t0)
        self.assertIsNotNone(s2.get(rtok, now=t0 + 6 * 86400))
        self.assertIsNone(s2.get(rtok, now=t0 + 6 * 86400 + 7 * 86400 + 1))
        # Absolute lifetime wins over activity for not-remember sessions.
        s3 = panelapi.Sessions()
        tok3, _ = s3.create(now=t0)
        t = t0 + 6 * 3600
        while t <= t0 + 6 * 86400 + 18 * 3600:
            self.assertIsNotNone(s3.get(tok3, now=t))
            t += 6 * 3600
        self.assertIsNone(s3.get(tok3, now=t0 + 7 * 86400 + 1))

    def test_session_limit_drop_clear(self):
        t0 = 1_700_000_000.0
        s = panelapi.Sessions()
        tokens = [s.create(now=t0 + i)[0] for i in range(17)]
        # The 17th create evicts the least recently seen session.
        self.assertIsNone(s.get(tokens[0], now=t0 + 20))
        for token in tokens[1:]:
            self.assertIsNotNone(s.get(token, now=t0 + 20))
        s.drop(tokens[1])
        self.assertIsNone(s.get(tokens[1], now=t0 + 20))
        s.clear()
        self.assertIsNone(s.get(tokens[2], now=t0 + 20))


class ThrottleTests(unittest.TestCase):
    def test_key(self):
        k = panelapi.Throttle.key
        self.assertEqual(k('1.2.3.4'), '1.2.3.4')
        self.assertEqual(k('2408:8207:1::abcd'), '2408:8207:1::/64')
        self.assertEqual(k('2408:8207:1::1'), '2408:8207:1::/64')
        self.assertEqual(k('::ffff:1.2.3.4'), '1.2.3.4')
        self.assertEqual(k('garbage'), 'unknown')

    def test_lockout_window_reset(self):
        t = 1_700_000_000.0
        th = panelapi.Throttle()
        key = th.key('1.2.3.4')
        for _ in range(4):
            th.fail(key, now=t)
            self.assertEqual(th.wait(key, now=t), 0)
        th.fail(key, now=t)
        wait = th.wait(key, now=t)
        self.assertTrue(0 < wait <= 601)
        self.assertEqual(th.wait(key, now=t + 601), 0)
        th2 = panelapi.Throttle()
        k2 = th2.key('5.6.7.8')
        for _ in range(5):
            th2.fail(k2, now=t)
        self.assertGreater(th2.wait(k2, now=t), 0)
        th2.reset(k2)
        self.assertEqual(th2.wait(k2, now=t), 0)

    def test_global_limit(self):
        t = 1_700_000_000.0
        th = panelapi.Throttle()
        for i in range(50):
            th.fail(th.key('10.0.0.' + str(i)), now=t)
        self.assertGreater(th.wait(th.key('10.0.0.1'), now=t), 0)
        self.assertEqual(th.wait(th.key('10.0.0.200'), now=t), 0)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.etc = pathlib.Path(cls.tmp.name) / 'etc'
        cls.data = pathlib.Path(cls.tmp.name) / 'data'
        cls.etc.mkdir(parents=True)
        cls.data.mkdir(parents=True)
        server.ROOT = cls.etc
        server.DATA = cls.data
        sms.DATA = cls.data
        sms.DB = cls.data / 'panel-sms.sqlite3'
        sms.CFG = cls.data / 'panel-sms-config.json'
        diagnostics.DATA = cls.data
        eventlog.DATA = cls.data
        # one EC20 on USB port 1-4, as on a gateway with a single modem
        modems.DATA = cls.data
        fakeusb.use(modems, cls.tmp.name)
        fakeusb.plug(cls.tmp.name, '1-4')
        modems.sync()
        (cls.data / 'panel-pjsip-base.conf').write_text(
            '[transport-udp]\ntype=transport\nprotocol=udp\nbind=0.0.0.0:5060\nallow_reload=yes\n')
        (cls.etc / 'pjsip.conf').write_text(
            '[transport-udp]\ntype=transport\nprotocol=udp\nbind=0.0.0.0:5060\n')
        (cls.data / 'panel-extensions.json').write_text(json.dumps([
            {'number': '1001', 'name': '客厅话机', 'password': 'seed-password-1001'},
            {'number': '1002', 'name': '手机 Linphone', 'password': 'seed-password-1002'},
        ], ensure_ascii=False))
        (cls.data / 'panel-sms-config.json').write_text(json.dumps(
            {'ami_user': 'x', 'ami_secret': 'y', 'bark_targets': []}))
        sms.init()
        server.AUTH = {'username': 'admin', 'password': PASSWORD}
        cls.cli = FakeCLI()
        server.cli = cls.cli
        diagnostics.configure(cls.cli, sms)
        panelapi.configure(cli=cls.cli, load=server.load, persist=server.persist, lock=server.LOCK,
                           auth=server.AUTH, change_password=server.change_panel_password,
                           sms=sms, diagnostics=diagnostics, eventlog=eventlog, modems=modems, apply_modems=server.apply_modems)
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), panelapi.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        panelapi.SESSIONS = panelapi.Sessions()
        panelapi.THROTTLE = panelapi.Throttle()
        panelapi.CACHE = panelapi.Cache()
        panelapi.DEV = False
        diagnostics._cache = {}
        server.AUTH.clear()
        server.AUTH.update({'username': 'admin', 'password': PASSWORD})
        self.cli.commands.clear()
        self.cli.overrides.clear()

    def check_headers(self, hdrs):
        self.assertEqual(hdrs.get('cache-control'), 'no-store')
        self.assertEqual(hdrs.get('x-content-type-options'), 'nosniff')
        self.assertEqual(hdrs.get('cross-origin-resource-policy'), 'same-origin')
        self.assertNotIn('python', hdrs.get('server', '').lower())

    def test_01_session_endpoint(self):
        c = Client(self.port)
        s, h, raw = c.call('GET', '/api/session', auth=False)
        self.assertEqual(s, 200)
        self.assertEqual(json.loads(raw), {'authenticated': False, 'version': panelapi.VERSION})
        self.check_headers(h)
        c.login()
        s, h, body = c.call_json('GET', '/api/session')
        self.assertEqual(s, 200)
        self.assertTrue(body['authenticated'])
        self.assertEqual(body['username'], 'admin')
        self.assertEqual(body['csrf'], c.csrf)
        self.assertEqual(body['version'], panelapi.VERSION)

    def test_02_diagnostics_requires_session(self):
        c = Client(self.port)
        s, h, raw = c.call('GET', '/api/diagnostics', auth=False)
        self.assertEqual(s, 401)
        self.assertNotIn('www-authenticate', h)
        basic = base64.b64encode(b'admin:' + PASSWORD.encode()).decode()
        s, h, raw = c.call('GET', '/api/diagnostics',
                           headers={'Authorization': 'Basic ' + basic}, auth=False)
        self.assertEqual(s, 401)
        self.assertNotIn('www-authenticate', h)

    def test_03_unknown_paths_404(self):
        c = Client(self.port)
        for path in ('/', '/api/nope'):
            s, h, raw = c.call('GET', path, auth=False)
            self.assertEqual(s, 404, path)
        c.login()
        for path in ('/', '/api/nope'):
            s, h, raw = c.call('GET', path)
            self.assertEqual(s, 404, path)

    def test_04_login_flow(self):
        c = Client(self.port)
        s, h, raw = c.call('POST', '/api/login',
                           {'username': 'admin', 'password': 'wrong-password'},
                           auth=False, csrf=False)
        self.assertEqual(s, 401)
        s, h, raw = c.login()
        self.assertEqual(s, 200)
        body = json.loads(raw)
        self.assertTrue(body['authenticated'])
        self.assertEqual(body['username'], 'admin')
        self.assertTrue(body['csrf'])
        cookie = h['set-cookie']
        self.assertTrue(cookie.startswith('__Host-ec20_session='))
        for part in ('Path=/', 'HttpOnly', 'SameSite=Strict', 'Secure'):
            self.assertIn(part, cookie)
        self.assertNotIn('Max-Age', cookie)
        self.check_headers(h)
        c2 = Client(self.port)
        s, h, raw = c2.login(remember=True)
        self.assertEqual(s, 200)
        self.assertIn('Max-Age=2592000', h['set-cookie'])
        panelapi.DEV = True
        try:
            c3 = Client(self.port)
            s, h, raw = c3.login()
            self.assertEqual(s, 200)
            cookie = h['set-cookie']
            self.assertTrue(cookie.startswith('ec20_session='))
            self.assertNotIn('Secure', cookie)
            s, h, body = c3.call_json('GET', '/api/session')
            self.assertEqual(s, 200)
            self.assertTrue(body['authenticated'])
        finally:
            panelapi.DEV = False

    def test_05_login_throttle(self):
        c = Client(self.port)
        v4 = {'X-Real-IP': '203.0.113.9'}
        for i in range(5):
            s, h, raw = c.call('POST', '/api/login',
                               {'username': 'admin', 'password': 'bad-password'},
                               headers=v4, auth=False, csrf=False)
            self.assertEqual(s, 401, i)
        s, h, raw = c.call('POST', '/api/login',
                           {'username': 'admin', 'password': PASSWORD},
                           headers=v4, auth=False, csrf=False)
        self.assertEqual(s, 429)
        body = json.loads(raw)
        self.assertIsInstance(body['retry_after'], int)
        self.assertGreater(body['retry_after'], 0)
        self.assertIn('retry-after', h)
        c2 = Client(self.port)
        s, h, raw = c2.call('POST', '/api/login',
                            {'username': 'admin', 'password': PASSWORD},
                            headers={'X-Real-IP': '203.0.113.10'}, auth=False, csrf=False)
        self.assertEqual(s, 200)
        v6 = {'X-Real-IP': '2001:db8:1:2::1'}
        for i in range(5):
            s, h, raw = c.call('POST', '/api/login',
                               {'username': 'admin', 'password': 'bad-password'},
                               headers=v6, auth=False, csrf=False)
            self.assertEqual(s, 401, i)
        s, h, raw = c.call('POST', '/api/login',
                           {'username': 'admin', 'password': PASSWORD},
                           headers={'X-Real-IP': '2001:db8:1:2::ffff'}, auth=False, csrf=False)
        self.assertEqual(s, 429)
        s, h, raw = c.call('POST', '/api/login',
                           {'username': 'admin', 'password': PASSWORD},
                           headers={'X-Real-IP': '2001:db8:1:3::1'}, auth=False, csrf=False)
        self.assertEqual(s, 200)

    def test_06_login_body_validation(self):
        c = Client(self.port)
        for payload, ctype in (({'username': 'admin'}, None),
                               ({'username': 123, 'password': 'x'}, None),
                               ('this is not json', 'application/json'),
                               ([1, 2, 3], 'application/json'),
                               ('{"a": 1}', 'text/plain')):
            headers = {'Content-Type': ctype} if ctype else None
            s, h, raw = c.call('POST', '/api/login', payload, headers=headers,
                               auth=False, csrf=False)
            self.assertEqual(s, 400, payload)
        s, h, raw = c.call('POST', '/api/login', b'x' * 9000,
                           headers={'Content-Type': 'application/json'},
                           auth=False, csrf=False)
        self.assertEqual(s, 400)

    def test_07_authenticated_gets(self):
        c = Client(self.port)
        s, h, raw = c.login()
        self.assertEqual(s, 200)
        # Extension 1003 is created here only so the list covers an offline endpoint;
        # it is removed again in `finally` to keep the seeded state for later tests.
        s, h, body = c.call_json('POST', '/api/extensions/save', {'number': '1003', 'name': '书房'})
        self.assertEqual(s, 200)
        self.assertTrue(body['created'])
        try:
            s, h, b = c.call_json('GET', '/api/diagnostics')
            self.assertEqual(s, 200)
            for key in ('state', 'host', 'repair'):
                self.assertIn(key, b)
            self.check_headers(h)

            s, h, b = c.call_json('GET', '/api/device')
            self.assertEqual(s, 200)
            self.assertIn('imei', b)
            self.assertIn('checked_at', b)
            self.check_headers(h)

            s, h, b = c.call_json('GET', '/api/extensions')
            self.assertEqual(s, 200)
            self.assertIn('sip', b)
            self.assertEqual(len(b['calls']), 2)
            for e in b['extensions']:
                self.assertNotIn('password', e)
            by_number = {e['number']: e for e in b['extensions']}
            self.assertTrue(by_number['1001']['online'])
            self.assertFalse(by_number['1003']['online'])
            self.check_headers(h)

            s, h, b = c.call_json('GET', '/api/extensions/secret?number=1001')
            self.assertEqual(s, 200)
            self.assertTrue(b['password'])
            s, h, b = c.call_json('GET', '/api/extensions/secret?number=9999')
            self.assertEqual(s, 404)

            s, h, b = c.call_json('GET', '/api/raw?name=device')
            self.assertEqual(s, 200)
            self.assertIn('output', b)
            s, h, b = c.call_json('GET', '/api/raw?name=bad')
            self.assertEqual(s, 400)

            s, h, b = c.call_json('GET', '/api/system')
            self.assertEqual(s, 200)
            self.assertEqual(b['panel_version'], panelapi.VERSION)
            self.assertEqual(b['asterisk_version'], '20.15.2')
            self.assertEqual(b['uptime_seconds'], 1055795)
            self.check_headers(h)

            s, h, b = c.call_json('GET', '/api/bark')
            self.assertEqual(s, 200)

            s, h, b = c.call_json('GET', '/api/incidents')
            self.assertEqual(s, 200)
            self.assertIn('items', b)
            s, h, b = c.call_json('GET', '/api/incidents?status=bad')
            self.assertEqual(s, 400)
            s, h, b = c.call_json('GET', '/api/incidents?limit=abc')
            self.assertEqual(s, 400)

            s, h, raw = c.call('GET', '/api/incidents.csv')
            self.assertEqual(s, 200)
            self.assertTrue(h['content-type'].startswith('text/csv'))
            self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
            self.assertIn('attachment', h['content-disposition'])
            self.check_headers(h)

            s, h, b = c.call_json('GET', '/api/availability')
            self.assertEqual(s, 200)
            self.assertEqual(len(b['days']), 14)
            s, h, b = c.call_json('GET', '/api/availability?days=0')
            self.assertEqual(s, 400)

            s, h, b = c.call_json('GET', '/api/sms/threads')
            self.assertEqual(s, 200)

            s, h, b = c.call_json('GET', '/api/sms/messages')
            self.assertEqual(s, 400)
        finally:
            c.call('POST', '/api/extensions/delete', {'number': '1003'})

    def test_08_extensions_crud(self):
        c = Client(self.port)
        c.login()
        body = {'number': '1003', 'name': '书房'}
        s, h, b = c.call('POST', '/api/extensions/save', body, csrf=False)
        self.assertEqual(s, 403)
        s, h, b = c.call('POST', '/api/extensions/save', body, csrf=False,
                         headers={'X-CSRF-Token': 'wrong-token'})
        self.assertEqual(s, 403)
        s, h, b = c.call_json('POST', '/api/extensions/save', body)
        self.assertEqual(s, 200)
        self.assertTrue(b['ok'])
        self.assertTrue(b['created'])
        self.check_headers(h)
        root = pathlib.Path(server.ROOT)
        self.assertIn('[1003](lan-endpoint)', (root / 'pjsip.conf').read_text())
        self.assertIn('exten => 1003,1,Dial(PJSIP/1003,30)', (root / 'extensions.conf').read_text())
        self.assertIn('module reload res_pjsip.so', self.cli.commands)
        self.assertIn('dialplan reload', self.cli.commands)
        items = json.loads((pathlib.Path(server.DATA) / 'panel-extensions.json').read_text())
        saved = next(e for e in items if e['number'] == '1003')
        self.assertGreaterEqual(len(saved['password']), 12)
        password = saved['password']
        s, h, b = c.call_json('POST', '/api/extensions/save', {'number': '1003', 'name': '新书房'})
        self.assertEqual(s, 200)
        self.assertFalse(b['created'])
        items = json.loads((pathlib.Path(server.DATA) / 'panel-extensions.json').read_text())
        self.assertEqual(next(e for e in items if e['number'] == '1003')['password'], password)
        for bad in ({'number': '12', 'name': 'x'},
                    {'number': '1003', 'name': 'bad\nname'},
                    {'number': '1003', 'name': '书房', 'password': 'short'}):
            s, h, b = c.call_json('POST', '/api/extensions/save', bad)
            self.assertEqual(s, 400, bad)
        s, h, b = c.call_json('POST', '/api/extensions/delete', {'number': '1003'})
        self.assertEqual(s, 200)
        s, h, b = c.call_json('POST', '/api/extensions/delete', {'number': '1003'})
        self.assertEqual(s, 400)

    def test_09_origin_rules(self):
        c = Client(self.port)
        c.login()
        payload = {'targets': []}
        cases = [
            ({'Origin': 'https://evil.example'}, 403),
            ({'Origin': 'http://127.0.0.1:%d' % self.port}, 200),
            ({'X-Forwarded-Host': 'panel.example.com:18080',
              'Origin': 'https://panel.example.com:18080'}, 200),
            ({'X-Forwarded-Host': 'panel.example.com:18080',
              'Origin': 'https://panel.example.com:7575'}, 403),
            ({'Sec-Fetch-Site': 'cross-site'}, 403),
            ({'Sec-Fetch-Site': 'same-site'}, 403),
            ({'Sec-Fetch-Site': 'same-origin'}, 200),
        ]
        for headers, expected in cases:
            s, h, b = c.call_json('POST', '/api/bark', payload, headers=headers)
            self.assertEqual(s, expected, headers)

    def test_10_auth_before_body(self):
        c = Client(self.port)
        s, h, raw = c.call('POST', '/api/repair', 'this is not json', auth=False, csrf=False)
        self.assertEqual(s, 401)
        s, h, raw = c.call('POST', '/api/nope', {'x': 1}, auth=False, csrf=False)
        self.assertEqual(s, 404)

    def test_11_logout(self):
        c = Client(self.port)
        c.login()
        s, h, b = c.call_json('POST', '/api/logout', {})
        self.assertEqual(s, 200)
        self.assertIn('Max-Age=0', h['set-cookie'])
        self.check_headers(h)
        s, h, b = c.call_json('GET', '/api/diagnostics')
        self.assertEqual(s, 401)

    def test_12_password_change(self):
        c = Client(self.port)
        c.login()
        s, h, b = c.call_json('POST', '/api/password', {
            'current_password': 'wrong-password',
            'new_password': 'brand-new-pass-1',
            'confirm_password': 'brand-new-pass-1'})
        self.assertEqual(s, 400)
        s, h, b = c.call_json('POST', '/api/password', {
            'current_password': PASSWORD,
            'new_password': 'brand-new-pass-1',
            'confirm_password': 'brand-new-pass-2'})
        self.assertEqual(s, 400)
        s, h, b = c.call_json('POST', '/api/password', {
            'current_password': PASSWORD,
            'new_password': 'short',
            'confirm_password': 'short'})
        self.assertEqual(s, 400)
        new = 'a-brand-new-password-99'
        s, h, raw = c.call('POST', '/api/password', {
            'current_password': PASSWORD,
            'new_password': new,
            'confirm_password': new})
        self.assertEqual(s, 200)
        self.assertIn('Max-Age=0', h['set-cookie'])
        s, h, b = c.call_json('GET', '/api/diagnostics')
        self.assertEqual(s, 401)
        s, h, raw = c.call('POST', '/api/login',
                           {'username': 'admin', 'password': PASSWORD},
                           auth=False, csrf=False)
        self.assertEqual(s, 401)
        s, h, raw = c.login(password=new)
        self.assertEqual(s, 200)
        auth = json.loads((pathlib.Path(server.DATA) / 'panel-auth.json').read_text())
        self.assertEqual(auth['password'], new)

    def test_13_repair(self):
        c = Client(self.port)
        c.login()
        self.cli.commands.clear()
        s, h, b = c.call_json('POST', '/api/repair', {})
        self.assertEqual(s, 202)
        self.assertEqual(b['state'], 'success')
        self.assertFalse(any('quectel restart' in cmd or 'AT+CFUN' in cmd
                             for cmd in self.cli.commands))
        self.cli.overrides['core show channels count'] = '1 active channels\n'
        diagnostics._cache = {}
        s, h, b = c.call_json('POST', '/api/modem/reboot', {})
        self.assertEqual(s, 409)

    def test_14_sms_flows(self):
        c = Client(self.port)
        c.login()
        base = time.time() - 3600
        id1 = sms.incoming('+8613800138000', 'a', 'ts1')
        id2 = sms.incoming('13800138000', 'b', 'ts2')
        id3 = 'f' * 32
        with sms.connect() as conn:
            conn.execute("INSERT INTO messages(id,direction,number,body,created,status,detail)"
                         " VALUES(?,?,?,?,?,?,?)",
                         (id3, 'out', '13800138000', 'out-body', 0, 'delivered', '已收到送达报告'))
        id4 = sms.incoming('10086', 'c', 'ts3')
        with sms.connect() as conn:
            for mid, ts in ((id1, base), (id2, base + 10), (id3, base + 20), (id4, base + 5)):
                conn.execute('UPDATE messages SET created=? WHERE id=?', (ts, mid))
        s, h, b = c.call_json('GET', '/api/sms/threads')
        self.assertEqual(s, 200)
        threads = b['threads']
        self.assertEqual(len(threads), 2)
        self.assertEqual(b['thread_total'], 2)
        s, h, b = c.call_json('GET', '/api/sms/threads?limit=1')
        self.assertEqual(s, 200)
        self.assertEqual(len(b['threads']), 1)
        self.assertEqual(b['thread_total'], 2)
        t0 = threads[0]
        self.assertEqual(t0['number'], '13800138000')
        self.assertEqual(t0['count'], 3)
        self.assertEqual(t0['in_count'], 2)
        self.assertEqual(t0['out_count'], 1)
        self.assertEqual(t0['reply_to'], '13800138000')
        self.assertEqual(threads[1]['number'], '10086')
        s, h, b = c.call_json('GET', '/api/sms/messages?number=13800138000')
        self.assertEqual(s, 200)
        self.assertEqual(len(b['messages']), 3)
        self.assertFalse(b['has_more'])
        self.assertEqual([m['body'] for m in b['messages']], ['a', 'b', 'out-body'])
        self.assertEqual([m['direction'] for m in b['messages']], ['in', 'in', 'out'])
        s, h, b = c.call_json('GET', '/api/sms/messages?number=13800138000&limit=2')
        self.assertEqual(s, 200)
        self.assertEqual(len(b['messages']), 2)
        self.assertTrue(b['has_more'])
        self.assertEqual([m['body'] for m in b['messages']], ['b', 'out-body'])
        before = b['messages'][0]['created']
        s, h, b = c.call_json('GET', '/api/sms/messages?number=13800138000&limit=2&before=%s' % before)
        self.assertEqual(s, 200)
        self.assertEqual(len(b['messages']), 1)
        self.assertFalse(b['has_more'])
        self.assertEqual(b['messages'][0]['body'], 'a')
        s, h, b = c.call_json('GET', '/api/sms/messages?number=13800138000&limit=0')
        self.assertEqual(s, 400)
        s, h, b = c.call_json('POST', '/api/sms/send',
                              {'number': '13800138000', 'body': '测试', 'id': 'a' * 32})
        self.assertEqual(s, 400)
        self.assertIn('短信控制服务未连接', b['error'])


    def test_sms_page_boundary_with_equal_timestamps(self):
        c = Client(self.port)
        c.login()
        rows = [('%032x' % i, '10001' if i % 2 else '+8610001', str(i), 'quectel0') for i in range(51)]
        rows.append(('e' * 32, '10001', 'other modem', 'quectel1'))
        with sms.connect() as db:
            db.executemany("INSERT INTO messages(id,direction,number,body,created,status,device) VALUES(?,'in',?,?,100,'received',?)", rows)
        path = '/api/sms/messages?number=10001&device=quectel0'
        first = c.call_json('GET', path)[2]
        self.assertTrue(first['has_more'])
        oldest = first['messages'][0]
        second = c.call_json('GET', path + '&before=100&before_cursor=%d' % oldest['cursor'])[2]
        self.assertEqual([m['body'] for m in second['messages'] + first['messages']], [str(i) for i in range(51)])
        self.assertFalse(second['has_more'])
        threads = c.call_json('GET', '/api/sms/threads?device=quectel0')[2]['threads']
        self.assertEqual(next(t for t in threads if t['number'] == '10001')['last']['body'], '50')
        for query in ('before_cursor=2', 'before=100&before_cursor=-1', 'before=nan', 'before=100&before_cursor=99999999999999999999'):
            self.assertEqual(c.call_json('GET', path + '&' + query)[0], 400)

    def test_15_sms_delete(self):
        c = Client(self.port)
        c.login()
        with sms.connect() as conn:
            conn.execute('DELETE FROM messages')
            conn.execute('DELETE FROM bark_deliveries')
            conn.execute('DELETE FROM bark_batches')
        cfg_path = self.data / 'panel-sms-config.json'
        original = cfg_path.read_text()
        cfg_path.write_text(json.dumps(
            {'ami_user': 'x', 'ami_secret': 'y',
             'bark_targets': [{'name': 'T', 'url': 'https://bark.invalid/key', 'enabled': True}]}))
        try:
            base = time.time() - 3600
            a1 = sms.incoming('+8613800138000', 'a1', 'd1')
            a2 = sms.incoming('13800138000', 'a2', 'd2')
            a3, a4 = 'e' * 32, 'd' * 32
            b1 = sms.incoming('10086', 'b1', 'd3')
            with sms.connect() as conn:
                conn.execute("INSERT INTO messages(id,direction,number,body,created,status,detail)"
                             " VALUES(?,?,?,?,?,?,?)",
                             (a3, 'out', '13800138000', 'out3', 0, 'delivered', ''))
                conn.execute("INSERT INTO messages(id,direction,number,body,created,status,detail)"
                             " VALUES(?,?,?,?,?,?,?)",
                             (a4, 'out', '+8613800138000', 'out4', 0, 'sending', ''))
                for mid, ts in ((a1, base), (a2, base + 10), (a3, base + 20), (a4, base + 30), (b1, base + 5)):
                    conn.execute('UPDATE messages SET created=? WHERE id=?', (ts, mid))

            def count():
                with sms.connect() as conn:
                    return conn.execute('SELECT count(*) FROM messages').fetchone()[0]

            # a. auth
            s, h, raw = c.call('POST', '/api/sms/delete', {'ids': [a1]}, auth=False, csrf=False)
            self.assertEqual(s, 401)
            s, h, raw = c.call('POST', '/api/sms/delete', {'ids': [a1]}, csrf=False)
            self.assertEqual(s, 403)
            self.assertEqual(count(), 5)

            # b. bad requests
            bad = [{}, {'ids': []}, {'ids': ['x'] * 101}, {'ids': [1]},
                   {'ids': [a1], 'number': '13800138000', 'through': 1},
                   {'number': '13800138000'}, {'number': '13800138000', 'through': 'x'},
                   {'number': '13800138000', 'through': True},
                   {'number': '', 'through': 1}, {'number': '13800138000', 'through': 1e12}]
            for payload in bad:
                s, h, b = c.call_json('POST', '/api/sms/delete', payload)
                self.assertEqual(s, 400, payload)
            self.assertEqual(count(), 5)

            # c. ids mode
            s, h, b = c.call_json('POST', '/api/sms/delete', {'ids': [a1, 'no-such-id']})
            self.assertEqual(s, 200)
            self.assertEqual(b, {'deleted': 1, 'skipped': 0})
            with sms.connect() as conn:
                self.assertIsNone(conn.execute('SELECT 1 FROM messages WHERE id=?', (a1,)).fetchone())
                self.assertIsNone(conn.execute('SELECT 1 FROM bark_batches WHERE message_id=?', (a1,)).fetchone())
                self.assertIsNone(conn.execute('SELECT 1 FROM bark_deliveries WHERE message_id=?', (a1,)).fetchone())
                self.assertIsNotNone(conn.execute('SELECT 1 FROM bark_batches WHERE message_id=?', (a2,)).fetchone())
                self.assertEqual(conn.execute("SELECT count(*) FROM bark_deliveries WHERE message_id=? AND status='pending'", (a2,)).fetchone()[0], 1)

            # d. sending is skipped
            s, h, b = c.call_json('POST', '/api/sms/delete', {'ids': [a4]})
            self.assertEqual(b, {'deleted': 0, 'skipped': 1})
            with sms.connect() as conn:
                self.assertIsNotNone(conn.execute('SELECT 1 FROM messages WHERE id=?', (a4,)).fetchone())

            # e. thread mode through=base+10 deletes only a2
            s, h, b = c.call_json('POST', '/api/sms/delete', {'number': '13800138000', 'through': base + 10})
            self.assertEqual(b, {'deleted': 1, 'skipped': 0})
            with sms.connect() as conn:
                for mid in (a3, a4, b1):
                    self.assertIsNotNone(conn.execute('SELECT 1 FROM messages WHERE id=?', (mid,)).fetchone())
                self.assertIsNone(conn.execute('SELECT 1 FROM messages WHERE id=?', (a2,)).fetchone())

            # f. through=base+30: a3 deleted, a4 skipped (sending)
            s, h, b = c.call_json('POST', '/api/sms/delete', {'number': '13800138000', 'through': base + 30})
            self.assertEqual(b, {'deleted': 1, 'skipped': 1})
            s, h, b = c.call_json('GET', '/api/sms/threads')
            self.assertEqual(len(b['threads']), 2)
            self.assertEqual(b['threads'][0]['number'], '13800138000')
            self.assertEqual(b['threads'][0]['count'], 1)

            # g. a4 no longer sending -> repeat deletes it
            with sms.connect() as conn:
                conn.execute("UPDATE messages SET status='unknown' WHERE id=?", (a4,))
            s, h, b = c.call_json('POST', '/api/sms/delete', {'number': '13800138000', 'through': base + 30})
            self.assertEqual(b, {'deleted': 1, 'skipped': 0})
            s, h, b = c.call_json('GET', '/api/sms/threads')
            self.assertEqual([t['number'] for t in b['threads']], ['10086'])
            self.assertEqual(b['thread_total'], 1)
            self.assertEqual(b['total'], 1)
            with sms.connect() as conn:
                self.assertEqual(conn.execute('SELECT count(*) FROM bark_batches').fetchone()[0], 1)
                self.assertEqual(conn.execute('SELECT count(*) FROM bark_deliveries').fetchone()[0], 1)

            # h. unknown number
            s, h, b = c.call_json('POST', '/api/sms/delete', {'number': '19999999999', 'through': base + 100})
            self.assertEqual(b, {'deleted': 0, 'skipped': 0})
        finally:
            cfg_path.write_text(json.dumps({'ami_user': 'x', 'ami_secret': 'y', 'bark_targets': []}))

    def test_16_agi_reads_full_variable(self):
        import contextlib
        import io
        body = '长' * 300
        b64 = base64.b64encode(body.encode('utf-8')).decode()
        stdin = io.StringIO('agi_callerid: 10010\nagi_calleridname: quectel0\nagi_x: y\n\n'
                            '200 result=1 (' + b64 + ')\n'
                            '200 result=1 (agi-ts-1)\n'
                            '200 result=1 (quectel1)\n')
        out = io.StringIO()
        old_stdin = sys.stdin
        sys.stdin = stdin
        try:
            with contextlib.redirect_stdout(out):
                sms.agi()
        finally:
            sys.stdin = old_stdin
        self.assertEqual(out.getvalue().splitlines(),
                         ['GET FULL VARIABLE ${SMS_BASE64}', 'GET FULL VARIABLE ${SMS_TS}', 'GET FULL VARIABLE ${QUECTELNAME}'])
        with sms.connect() as conn:
            rows = conn.execute("SELECT number,body,source_ts,device FROM messages WHERE direction='in' AND number='10010'").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['body'], body)
        self.assertEqual(rows[0]['source_ts'], 'agi-ts-1')
        self.assertEqual(rows[0]['device'], 'quectel1')   # the modem the driver named, not the default one


if __name__ == '__main__':
    unittest.main()
