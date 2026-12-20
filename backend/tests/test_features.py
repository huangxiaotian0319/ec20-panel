"""Tests for the 2.2 features: SMS report semantics and code extraction, spare-port modem queries,
signal history, call log / notifications / blacklist, eSIM (simulated lpac), generated Asterisk
configuration, and the HTTP endpoints in front of them.

Run: python3 backend/tests/test_features.py
"""
import fcntl
import json
import pathlib
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from unittest.mock import patch

BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / 'tests'))
sys.path.insert(0, str(BACKEND / 'fixtures'))

import panelapi
import server
import sms
import diagnostics
import eventlog
import calls
import esim
import metrics
import modem
import modems
import fakeusb
from test_panelapi import Client, FakeCLI, PASSWORD, fixture

TMP = tempfile.TemporaryDirectory()
ROOT = pathlib.Path(TMP.name)
ETC, DATA, LOG = ROOT / 'etc', ROOT / 'data', ROOT / 'log'
for d in (ETC, DATA, LOG):
    d.mkdir()
server.ROOT, server.DATA = ETC, DATA
sms.DATA, sms.DB, sms.CFG = DATA, DATA / 'panel-sms.sqlite3', DATA / 'panel-sms-config.json'
diagnostics.DATA = eventlog.DATA = calls.DATA = metrics.DATA = modems.DATA = DATA
# one EC20 on USB port 1-4, as on a gateway with a single modem
fakeusb.use(modems, ROOT)
fakeusb.plug(ROOT, '1-4')
modems.sync()
calls.CDR_DB = LOG / 'master.db'
TARGET = {'name': 'T', 'url': 'https://bark.invalid/key', 'enabled': True}


def write_config(targets):
    sms.CFG.write_text(json.dumps({'ami_user': 'x', 'ami_secret': 'y', 'bark_targets': targets}))


class Cli(FakeCLI):
    """FakeCLI plus an in-memory Asterisk database, printed the way `database show` prints it."""

    def __init__(self):
        super().__init__()
        self.db = {}

    def __call__(self, command):
        words = command.split()
        if words[:2] == ['database', 'put']:
            self.db['/%s/%s' % (words[2], words[3])] = words[4]
            return 'Updated database successfully'
        if words[:2] == ['database', 'del']:
            self.db.pop('/%s/%s' % (words[2], words[3]), None)
            return 'Database entry removed.'
        if words[:2] == ['database', 'show']:
            rows = ['%-50s: %-25s' % (k, v) for k, v in sorted(self.db.items()) if k.startswith('/' + words[2] + '/')]
            return '\n'.join(rows + ['%d results found.' % len(rows)])
        return super().__call__(command)


pushes = []


def record_push(url, title, body, **extra):
    pushes.append({'title': title, 'body': body, **extra})
    return True


def wait_pushes(count, timeout=3.0):
    deadline = time.time() + timeout
    while len(pushes) < count and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.05)
    return list(pushes)


AT = {
    'AT+QNWINFO': '+QNWINFO: "FDD LTE","46000","LTE BAND 3",1300',
    'AT+QENG="servingcell"': '+QENG: "servingcell","NOCONN","LTE","FDD",460,00,2B3C40D,110,1300,3,5,5,4E21,-103,-19,-63,-9,29',
    'AT+QCSQ': '+QCSQ: "LTE",-62,-102,66,-18',
    'AT+QSPN': '+QSPN: "CHINA MOBILE","CMCC","CMCC",0,"46000"',
    'AT+QCCID': '+QCCID: 89860012345678901232',
    'AT+CPIN?': '+CPIN: READY',
    'AT+QSIMSTAT?': '+QSIMSTAT: 0,1',
    'AT+QCFG="ims"': '+QCFG: "ims",1,1',
    'AT+QCFG="nwscanmode"': '+QCFG: "nwscanmode",0',
    'AT+CGDCONT?': '+CGDCONT: 1,"IPV4V6","cmnet","0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0",0,0,0,0\r\n+CGDCONT: 5,"IPV4V6","ims","0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0",0,0,0,0',
    'AT+CGACT?': '+CGACT: 1,0\r\n+CGACT: 5,1',
    'AT+QTEMP': '+QTEMP: 35,33,31',
    'AT+QGMR': 'EC20CEFAGR08A03M4G',
    'AT+COPS?': '+COPS: 0,0,"CHINA MOBILE",7',
    'AT+CEREG?': '+CEREG: 0,1',
    'AT+CREG?': '+CREG: 2,1,"4E21","2B3C40D",7',
    'AT+QCFG="roamservice"': '+QCFG: "roamservice",255',
    'AT+COPS=?': '+COPS: (2,"CHINA MOBILE","CMCC","46000",7),(1,"CHN-UNICOM","UNICOM","46001",7),(3,"CHN-CT","CT","46011",7),(1,"CHINA MOBILE","CMCC","46000",0),,(0-4),(0-2)',
}
sent_at = []
replies = {}     # what a test wants the modem to answer: '' is a bare OK, 'ERROR' or '+CME ERROR: n' a refusal
gate = threading.Event()   # cleared by a test that wants AT+COPS=? to take a while
gate.set()


def fake_exchange(command, timeout=3.0, device=None):
    """Byte-for-byte reply framing captured from a real EC20 (QTEMP has no blank line before OK)."""
    sent_at.append(command)
    if command == 'AT+COPS=?':
        gate.wait(5)
    answer = replies.get(command, AT.get(command))
    if answer is None or answer.startswith(('ERROR', '+CM')):
        return '\r\n' + (answer or 'ERROR') + '\r\n'
    return '\r\n' + answer + ('\r\nOK\r\n' if command == 'AT+QTEMP' else '\r\n\r\nOK\r\n')


def settle(device='quectel0'):
    """Wait for the background job of a modem and return it."""
    deadline = time.time() + 5
    while modem.running(device) and time.time() < deadline:
        time.sleep(0.01)
    return modem._jobs.get(device)


def cdr_table():
    c = sqlite3.connect(calls.CDR_DB)
    c.execute('CREATE TABLE IF NOT EXISTS cdr (AcctId INTEGER PRIMARY KEY, ' + ', '.join(calls.CDR_COLUMNS) + ')')
    c.execute('DELETE FROM cdr')
    c.commit()
    return c


def leg(c, link, start, channel, dstchannel, src, dst, lastapp, lastdata, duration, billsec, disposition, context='incoming-mobile', userfield=''):
    """Row shapes copied from what Asterisk 20.15 wrote in deploy/selftest.sh."""
    answered = start + duration - billsec if disposition == 'ANSWERED' else 0
    c.execute('INSERT INTO cdr(' + ', '.join(calls.CDR_COLUMNS) + ') VALUES(' + ','.join('?' * len(calls.CDR_COLUMNS)) + ')',
              ('%.6f' % start, '%.6f' % answered, '%.6f' % (start + duration), '"" <%s>' % src, src, dst, context, channel, dstchannel,
               lastapp, lastdata, str(duration), str(billsec), disposition, link + 'u', link, userfield))
    c.commit()


RING = 'PJSIP/1001&PJSIP/1002,45'


class SmsTests(unittest.TestCase):
    def setUp(self):
        write_config([])
        sms.init()
        with sms.connect() as c:
            for table in ('messages', 'bark_batches', 'bark_deliveries'):
                c.execute('DELETE FROM ' + table)

    def out(self, ident, status):
        with sms.connect() as c:
            c.execute('INSERT INTO messages(id,direction,number,body,created,status,detail) VALUES(?,?,?,?,?,?,?)', (ident, 'out', '10086', 'YE', time.time(), status, 'x'))

    def row(self, ident):
        with sms.connect() as c:
            return dict(c.execute('SELECT status,detail FROM messages WHERE id=?', (ident,)).fetchone())

    def test_extract_code(self):
        cases = {
            '【示例银行】验证码 483920，您正在进行转账，请勿泄露。': '483920',
            '您尾号6688的账户正在登录，验证码552098，5分钟内有效': '552098',
            '验证码5分钟内有效：7261': '7261',
            'Your verification code is 482913. Do not share it.': '482913',
            '482913 is your code': '482913',
            '【便民服务】取件码 6-2-8041，48小时内有效。': None,
            '您本月消费 128.00 元，余额 2450 元': None,
            '动态密码：12345678（10分钟有效）': '12345678',
            '校验码 123，请查收': None,
            '验证码 13800138000': None,
            '': None,
        }
        for body, want in cases.items():
            self.assertEqual(sms.extract_code(body), want, body)
        self.assertIsNone(sms.extract_code(None))

    def test_report_types(self):
        a, b, c, d, e = ('a' * 32, 'b' * 32, 'c' * 32, 'd' * 32, 'e' * 32)
        for ident, status in ((a, 'submitted'), (b, 'queued'), (c, 'submitted'), (d, 'submitted'), (e, 'delivered')):
            self.out(ident, status)
        # Type 2: the driver stopped waiting for a delivery report. This used to be recorded as a failed send.
        sms.report({'Payload': a, 'Success': '0', 'Type': '2'})
        self.assertEqual(self.row(a), {'status': 'submitted', 'detail': '模组已发出；有效期内未收到送达报告'})
        sms.report({'Payload': b, 'Success': '0', 'Type': '2'})
        self.assertEqual(self.row(b)['status'], 'unknown')
        # Type 0: the modem refused the message.
        sms.report({'Payload': c, 'Success': '0', 'Type': '0'})
        self.assertEqual(self.row(c)['status'], 'failed')
        # Type 1: delivery report from the network.
        sms.report({'Payload': d, 'Success': '1', 'Type': '1'})
        self.assertEqual(self.row(d)['status'], 'delivered')
        sms.report({'Payload': e, 'Success': '0', 'Type': '2'})
        self.assertEqual(self.row(e), {'status': 'delivered', 'detail': 'x'})
        sms.report({'Payload': 'not-an-id', 'Success': '0', 'Type': '2'})

    def test_send_sets_validity(self):
        seen = []

        class Ami:
            def __init__(self, *_):
                pass

            def write(self, fields):
                seen.append(dict(fields))

            def read(self):
                return {'ActionID': seen[-1]['ActionID'], 'Response': 'Success'}

            def close(self):
                pass

        log = ROOT / 'messages'
        log.write_text('')
        old = sms.AMI, sms.AMI_UP, sms._confirm_sent, sms.ASTLOG
        sms.AMI, sms.AMI_UP, sms._confirm_sent, sms.ASTLOG = Ami, True, lambda *_: True, log
        try:
            result = sms.send({'number': '10086', 'body': 'YE', 'id': 'f' * 32})
        finally:
            sms.AMI, sms.AMI_UP, sms._confirm_sent, sms.ASTLOG = old
        self.assertEqual(result['status'], 'submitted')
        self.assertEqual(seen[0]['Validity'], '1440')
        self.assertEqual(seen[0]['Report'], 'yes')
        # the report that used to arrive right away no longer turns the row into a failure
        sms.report({'Payload': 'f' * 32, 'Success': '0', 'Type': '2'})
        self.assertEqual(self.row('f' * 32)['status'], 'submitted')

    def test_report_wins_the_race_with_the_ami_reply(self):
        request = {'id': 'a' * 32, 'device': 'quectel1', 'number': '10086', 'body': 'YE'}

        def reply():
            sms.report({'Payload': request['id'], 'Device': 'quectel1', 'Success': '0', 'Type': '0'})
            return {'ActionID': request['id'], 'Response': 'Success'}

        with patch.object(sms, 'AMI_UP', True), patch.object(sms, 'AMI') as ami:
            ami.return_value.read.side_effect = reply
            result = sms.send(request)
            self.assertEqual(result, {'id': request['id'], 'status': 'failed', 'detail': '模块发送失败'})
            self.assertEqual(sms.send(request), result)
            ami.return_value.write.assert_called_once()

    def test_retries_only_replay_the_original_submission(self):
        request = {'id': 'a' * 32, 'device': 'quectel1', 'number': '10086', 'body': 'YE'}

        def lost_reply():
            time.sleep(.05)  # let the other callers arrive before the first submit finishes
            raise ConnectionError('response lost')

        with patch.object(sms, 'AMI_UP', True), patch.object(sms, 'AMI') as ami, ThreadPoolExecutor(6) as pool:
            ami.return_value.read.side_effect = lost_reply
            results = list(pool.map(sms.send, [request] * 12))
            self.assertEqual(results[0]['status'], 'unknown')
            self.assertEqual(results, [results[0]] * 12)
            with patch.object(sms, 'AMI_UP', False):
                self.assertEqual(sms.send(request), {'id': request['id'], **self.row(request['id'])})
            for change in ({'number': '10010'}, {'body': 'another'}, {'device': 'quectel0'}, {'number': 123}, {'id': 42}):
                with self.assertRaises(ValueError):
                    sms.send({**request, **change})
            ami.return_value.write.assert_called_once()

    def test_incomplete_ami_reply_is_not_a_definite_failure(self):
        request = {'id': 'd' * 32, 'number': '10086', 'body': 'YE'}
        with patch.object(sms, 'AMI_UP', True), patch.object(sms, 'AMI') as ami:
            ami.return_value.read.return_value = {'ActionID': request['id']}
            self.assertEqual(sms.send(request)['status'], 'unknown')
            self.assertEqual(sms.send(request)['status'], 'unknown')
            ami.return_value.write.assert_called_once()

    def test_report_requires_matching_modem_and_recognized_result(self):
        ident = 'c' * 32
        self.out(ident, 'queued')
        report = {'Payload': ident, 'Device': 'quectel0', 'Type': '1', 'Success': '1'}
        for change in ({'Device': 'quectel1'}, {'Success': '?'}, {'Type': '9'}, {'Payload': None}):
            sms.report({**report, **change})
            self.assertEqual(self.row(ident)['status'], 'queued')
        sms.report({**report, 'Success': '0'})
        sms.report({**report, 'Type': '0'})
        self.assertEqual(self.row(ident)['status'], 'delivery_failed')

    def test_concurrent_timestamped_rereads_are_one_sms(self):
        with ThreadPoolExecutor(6) as pool:
            ids = list(pool.map(lambda _: sms.incoming('10086', 'same', 'ts', 'quectel1'), range(12)))
        self.assertEqual(len(set(ids)), 1)
        self.assertNotEqual(sms.incoming('10086', 'same', 'ts', 'quectel0'), ids[0])

    def test_bark_copy_value(self):
        write_config([TARGET])
        old = sms._post_bark
        sms._post_bark = record_push
        pushes.clear()
        try:
            sms.incoming('95588', '【示例银行】验证码 483920，请勿泄露。', 't1')
            sms.incoming('10086', '您的话费余额为 25.30 元。', 't2')
            while sms.process_bark_once():
                pass
        finally:
            sms._post_bark = old
        by_title = {p['title']: p for p in pushes}
        self.assertEqual(by_title['收到短信 · 95588'].get('copy'), '483920')
        self.assertNotIn('copy', by_title['收到短信 · 10086'])


class ModemTests(unittest.TestCase):
    @staticmethod
    def idle(device):
        return device == 'quectel0'

    def setUp(self):
        self.old = modem.exchange, modem.available
        modem.exchange, modem.available = fake_exchange, lambda device=None: True
        modem._cache, modem._jobs, modem._scans, modem._selection = {}, {}, {}, {}
        sent_at.clear()
        replies.clear()

    def tearDown(self):
        settle()
        modem.exchange, modem.available = self.old
        modem.WAIT = 5

    def test_only_listed_read_queries(self):
        self.assertTrue(all(c.startswith('AT+') and not any(x in c for x in ('=1', '=0', 'CFUN', 'CMGD', 'CMGS', 'QPOWD')) for c in modem.QUERIES.values()))
        with self.assertRaises(KeyError):
            modem.at('AT+CFUN=1,1')
        self.assertEqual(sent_at, [])

    def test_reply_framing(self):
        self.assertEqual(modem.at('temperature'), ['+QTEMP: 35,33,31'])  # single CRLF before OK
        self.assertEqual(modem.at('firmware'), ['EC20CEFAGR08A03M4G'])
        self.assertEqual(len(modem.at('contexts')), 2)
        modem.exchange = lambda command, timeout=3.0, device=None: command + '\r\r\n+QCSQ: "LTE",-62,-102,66,-18\r\n\r\nOK\r\n'  # port with echo on
        self.assertEqual(modem.at('quality'), ['+QCSQ: "LTE",-62,-102,66,-18'])
        modem.exchange = lambda command, timeout=3.0, device=None: '\r\n+CME ERROR: 10\r\n'
        with self.assertRaises(modem.ModemError):
            modem.at('iccid')

    def test_cellular(self):
        d = modem.cellular()
        self.assertTrue(d['available'])
        self.assertEqual(d['network'], {'act': 'FDD LTE', 'plmn': '46000', 'band': 'LTE BAND 3', 'channel': 1300})
        self.assertEqual(d['operator'], {'name': 'CHINA MOBILE', 'short': 'CMCC'})
        cell = d['cell']
        self.assertEqual((cell['state'], cell['rat'], cell['duplex'], cell['mcc'], cell['mnc'], cell['pci'], cell['earfcn'], cell['band'], cell['bandwidth_mhz'], cell['tac']),
                         ('NOCONN', 'LTE', 'FDD', '460', '00', 110, 1300, 3, 20, '4E21'))
        self.assertEqual((cell['enb'], cell['sector']), (0x2B3C40D >> 8, 0x0D))
        self.assertEqual(d['signal'], {'rsrp': -103, 'rsrq': -19, 'rssi': -63, 'sinr': -9})
        self.assertEqual(d['sim'], {'iccid': '89860012345678901232', 'ready': True, 'inserted': True})
        self.assertEqual(d['ims'], {'enabled': True, 'volte': True})
        self.assertEqual(d['contexts'], [{'cid': 1, 'apn': 'cmnet', 'active': False}, {'cid': 5, 'apn': 'ims', 'active': True}])
        self.assertEqual((d['temperature'], d['firmware'], d['scan_mode'], d['errors']), (35, 'EC20CEFAGR08A03M4G', '自动', []))
        count = len(sent_at)
        modem.cellular()
        self.assertEqual(len(sent_at), count)  # cached
        modem.cellular(fresh=True)
        self.assertEqual(len(sent_at), 2 * count)

    def test_quality_and_failures(self):
        self.assertEqual(modem.signal(), {'rat': 'LTE', 'rssi': -62, 'rsrp': -102, 'sinr': -7, 'rsrq': -18})
        self.assertEqual(modem.parse_quality(['+QCSQ: "NOSERVICE"'])['rsrp'], None)
        self.assertEqual(modem.parse_cell(['+QENG: "servingcell","SEARCH"']), None)
        self.assertEqual(modem.parse_cell(['+QENG: "servingcell","LIMSRV","GSM",460,00,4E21,2A3B,25,60,-,-71,255,255,0,38,38,1,-,-,-,-,-,-,-,-,-,"-"']), {'state': 'LIMSRV', 'rat': 'GSM'})
        modem.exchange = lambda command, timeout=3.0, device=None: '\r\nERROR\r\n' if 'QTEMP' in command else fake_exchange(command)
        d = modem.cellular(fresh=True)
        self.assertTrue(d['available'])
        self.assertIsNone(d['temperature'])
        self.assertEqual(len(d['errors']), 1)

        def dead(command, timeout=3.0, device=None):
            raise OSError('gone')
        modem.exchange = dead
        self.assertFalse(modem.cellular(fresh=True)['available'])
        modem.available = lambda device=None: False
        self.assertFalse(modem.cellular()['available'])


    def test_busy_port_shows_last_reading(self):
        first = modem.cellular()
        modem.WAIT = 0.05
        with modem.lock():     # a scan or lpac holds the port
            started = time.time()
            self.assertEqual(modem.cellular(fresh=True), {**first, 'busy': True})
            modem._cache = {}
            d = modem.cellular(fresh=True)
            self.assertEqual((d['available'], '占用' in d['reason']), (False, True))
            self.assertLess(time.time() - started, 1)    # gives up at the first query, not once per query
            self.assertEqual(modem.network()['available'], True)
            self.assertNotIn('mode', modem.network())

    def test_selection(self):
        self.assertEqual(modem.parse_operators([AT['AT+COPS=?']]), [
            {'plmn': '46000', 'name': 'CHINA MOBILE', 'status': 'current', 'act': 7, 'rat': '4G'},
            {'plmn': '46001', 'name': 'CHN-UNICOM', 'status': 'available', 'act': 7, 'rat': '4G'},
            {'plmn': '46011', 'name': 'CHN-CT', 'status': 'forbidden', 'act': 7, 'rat': '4G'},
            {'plmn': '46000', 'name': 'CHINA MOBILE', 'status': 'available', 'act': 0, 'rat': '2G'}])
        self.assertEqual(modem.parse_operators(['+COPS: (1,"","","26001"),,(0-4),(0-2)']), [{'plmn': '26001', 'name': '26001', 'status': 'available', 'act': None, 'rat': None}])
        d = modem.selection()
        self.assertEqual({k: d[k] for k in ('mode', 'operator', 'act', 'rat', 'roaming', 'registration', 'data')},
                         {'mode': 'auto', 'operator': 'CHINA MOBILE', 'act': '4G', 'rat': 'auto', 'roaming': 'auto',
                          'registration': {'lte': 'home', 'cs': 'home'}, 'data': {'cid': 1, 'apn': 'cmnet', 'active': False}})
        # searching with a roaming card, as on a real EC20 that has not found a network yet
        replies.update({'AT+COPS?': '+COPS: 0', 'AT+CEREG?': '+CEREG: 0,2', 'AT+CREG?': '+CREG: 2,2', 'AT+QCFG="nwscanmode"': '+QCFG: "nwscanmode",3',
                        'AT+QCFG="roamservice"': '+QCFG: "roamservice",1', 'AT+CGDCONT?': '+CGDCONT: 1,"IPV4V6","","0.0.0.0",0,0,0,0\r\n+CGDCONT: 2,"IPV4V6","ims","0.0.0.0",0,0,0,0\r\n+CGDCONT: 3,"IPV4V6","SOS","0.0.0.0",0,0,0,1',
                        'AT+CGACT?': '+CGACT: 1,1\r\n+CGACT: 2,0\r\n+CGACT: 3,0'})
        d = modem.selection()
        self.assertEqual((d['mode'], d['operator'], d['act'], d['rat'], d['roaming'], d['registration'], d['data']),
                         ('auto', None, None, '4g', 'off', {'lte': 'searching', 'cs': 'searching'}, {'cid': 1, 'apn': '', 'active': True}))
        replies.update({'AT+COPS?': '+COPS: 1,2,"46001",7', 'AT+CEREG?': '+CEREG: 0,3', 'AT+QCFG="nwscanmode"': '+QCFG: "nwscanmode",6', 'AT+QCFG="roamservice"': 'ERROR', 'AT+CGACT?': 'ERROR'})
        d = modem.selection()
        self.assertEqual((d['mode'], d['operator'], d['rat'], d['roaming'], d['registration']['lte'], d['data']), ('manual', '46001', None, None, 'denied', None))

    def test_select_job(self):
        replies.update({'AT+QCFG="nwscanmode",3,1': '', 'AT+QCFG="roamservice",2,1': '', 'AT+COPS=1,2,"46001",7': '', 'AT+COPS=0': ''})
        job = modem.start_select({'operator': '46001', 'act': 7, 'rat': '4g', 'roaming': 'on'}, quiet=self.idle)
        self.assertEqual(job['kind'], 'select')
        self.assertEqual((settle()['state'], settle()['message']), ('done', '设置已写入模组'))
        self.assertEqual(sent_at, ['AT+QCFG="nwscanmode",3,1', 'AT+QCFG="roamservice",2,1', 'AT+COPS=1,2,"46001",7'])
        sent_at.clear()
        modem.start_select({'operator': 'auto', 'rat': 'auto', 'roaming': 'auto'}, quiet=self.idle)
        self.assertEqual(settle()['state'], 'failed')      # the fake modem has no answer for nwscanmode 0: nothing after it is sent
        self.assertEqual(sent_at, ['AT+QCFG="nwscanmode",0,1'])
        self.assertIn('没有接受设置（ERROR）', settle()['message'])
        # an operator that refuses the card is not kept
        sent_at.clear()
        replies['AT+COPS=1,2,"46011"'] = '+CME ERROR: 30'
        modem.start_select({'operator': '46011'}, quiet=self.idle)
        self.assertEqual((settle()['state'], settle()['message']), ('failed', '没有注册上所选的运营商（+CME ERROR: 30），已恢复自动选网'))
        self.assertEqual(sent_at, ['AT+COPS=1,2,"46011"', 'AT+COPS=0'])
        replies['AT+COPS=0'] = 'ERROR'
        modem.start_select({'operator': '46011'}, quiet=self.idle)
        self.assertIn('恢复自动选网也没有成功', settle()['message'])
        sent_at.clear()
        for bad in ({}, {'rat': '5g'}, {'roaming': True}, {'operator': '460'}, {'operator': 46001}, {'operator': '46001', 'act': 1}, {'operator': '46001', 'act': False}, {'operator': '46001"\rAT+QPOWD', 'act': 7}):
            with self.assertRaises(ValueError, msg=bad):
                modem.start_select(bad, quiet=self.idle)
        self.assertEqual(sent_at, [])

    def test_scan_and_data_jobs(self):
        with self.assertRaises(modem.ModemBusy):
            modem.start_data(True, quiet=None)
        self.assertEqual(sent_at, [])
        gate.clear()
        try:
            job = modem.start_scan(quiet=self.idle)
            self.assertEqual((job['kind'], job['state'], modem.running()), ('scan', 'running', True))
            with self.assertRaises(modem.ModemBusy):      # one job per modem
                modem.start_select({'rat': '4g'}, quiet=self.idle)
            # the repair lock is held meanwhile, so the watchdog (flock -n) and a manual repair stay out
            with (DATA / 'ec20-repair.lock').open('a') as other:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(modem.network()['job']['state'], 'running')
        finally:
            gate.set()
        self.assertEqual((settle()['state'], settle()['message']), ('done', '扫描完成，找到 4 个网络'))
        self.assertEqual([o['plmn'] for o in modem.network()['scan']['operators']], ['46000', '46001', '46011', '46000'])
        with (DATA / 'ec20-repair.lock').open('a') as other:     # released afterwards
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(modem.ModemBusy) as raised:  # and a job does not start while a repair holds it
                modem.start_scan(quiet=self.idle)
            self.assertIn('巡检或修复', str(raised.exception))
        replies['AT+COPS=?'] = '+CME ERROR: 3'
        modem.start_scan(quiet=self.idle)
        self.assertEqual((settle()['state'], settle()['message']), ('failed', '扫描失败：+CME ERROR: 3'))
        self.assertEqual(len(modem.network()['scan']['operators']), 4)     # the earlier result stays
        sent_at.clear()
        replies.update({'AT+CGACT=1,1': '', 'AT+CGACT=0,1': '+CME ERROR: 30'})
        modem.start_data(True, quiet=self.idle)
        self.assertEqual((settle()['state'], sent_at[-1]), ('done', 'AT+CGACT=1,1'))
        modem.start_data(False, quiet=self.idle)
        self.assertEqual((settle()['state'], settle()['message']), ('failed', '模组没有断开数据连接（+CME ERROR: 30）'))
        replies['AT+CGDCONT?'] = '+CGDCONT: 2,"IPV4V6","ims","0.0.0.0",0,0,0,0'
        modem.start_data(True, quiet=self.idle)
        self.assertIn('读不到模组的数据连接', settle()['message'])
        with self.assertRaises(ValueError):
            modem.start_data('on', quiet=self.idle)

    def test_console(self):
        for text, readonly in (('AT', True), ('ATI', True), ('AT&V', True), ('AT+CPIN?', True), ('at+cops?', True), ('AT+QCFG="usbnet"', False),
                               ('AT+CSQ', False), ('AT+QENG="servingcell"', False), ('AT+CFUN=1,1', False), ('AT+QCFG="nwscanmode",3,1', False), ('AT+CREG=?', False)):
            self.assertEqual(modem.check(' ' + text + ' '), (text, readonly), text)
        for text in ('', 'hello', None, 5, 'AT' + 'X' * 201, 'AT+CSQ\rAT+QPOWD', 'AT+QPOWD', 'at+qpowd=1', 'AT + QPOWD', 'AT+CSQ;+QPOWD', 'ATD10086;', 'ATE0', 'ATZ', 'AT&F',
                     'AT$QCRMCALL=1,1', 'AT+EGMR=1,7,"860000000000000"', 'AT+QCFG="usbnet",1', 'AT+QCFG = "usbcfg",0x2C7C,0x0125,1,1,1,1,1,0,0', 'AT+QPRTPARA=3',
                     'AT+QFASTBOOT', 'AT+CMGS="10086"', 'AT+CLCK="SC",1,"1234"', 'AT+QNVFW="/nv/item_files/x",01', 'AT+COPS=?', 'AT+COPS=2', 'AT+CGDATA="PPP",1'):
            with self.assertRaises(ValueError, msg=text):
                modem.check(text)
        d = modem.console(' AT+QCSQ ')
        self.assertEqual((d['command'], d['lines'], d['ok']), ('AT+QCSQ', ['+QCSQ: "LTE",-62,-102,66,-18', 'OK'], True))
        d = modem.console('AT+NOSUCH?')
        self.assertEqual((d['lines'], d['ok']), (['ERROR'], False))
        replies['AT+CMEE?'] = '+CME ERROR: 10'
        self.assertEqual(modem.console('AT+CMEE?', 45)['lines'], ['+CME ERROR: 10'])
        sent_at.clear()
        for text, timeout in (('AT+QPOWD', 10), ('AT+CSQ', 0), ('AT+CSQ', 46), ('AT+CSQ', True), ('AT+CSQ', '10')):
            with self.assertRaises(ValueError):
                modem.console(text, timeout)
        self.assertEqual(sent_at, [])

        def silent(command, timeout=3.0, device=None):
            raise modem.ModemError('模组没有在限定时间内应答')
        modem.exchange = silent
        with self.assertRaises(modem.ModemError):
            modem.console('AT+CSQ', 1)
        modem.exchange = lambda command, timeout=3.0, device=None: (_ for _ in ()).throw(OSError('/dev/ec20/quectel0-side'))
        with self.assertRaises(modem.ModemError) as raised:
            modem.console('AT+CSQ')
        self.assertNotIn('/dev', str(raised.exception))
        modem.available = lambda device=None: False
        with self.assertRaises(modem.ModemError):
            modem.console('AT+CSQ')


class MetricsTests(unittest.TestCase):
    def test_series(self):
        metrics.init()
        with metrics.connect() as c:
            c.execute('DELETE FROM samples')
        now = 1795363200
        for i in range(120):
            metrics.record({'dbm': -60 - i % 2, 'rsrp': -100, 'rsrq': -12, 'sinr': 10, 'registered': i != 30}, now - (119 - i) * 60)
        s = metrics.series(2, now)
        self.assertEqual((s['hours'], s['bucket_seconds'], len(s['points'])), (2, 60, 120))
        self.assertEqual(s['points'][0], {'t': now - 119 * 60 - (now - 119 * 60 - s['since']) % 60, 'dbm': -60, 'rsrp': -100, 'rsrq': -12, 'sinr': 10, 'registered': True})
        self.assertFalse(s['points'][30]['registered'])
        self.assertEqual(s['latest']['ts'], now)
        day = metrics.series(24, now)
        self.assertEqual(day['bucket_seconds'], 360)
        self.assertLessEqual(len(day['points']), 21)
        self.assertEqual(sum(not p['registered'] for p in day['points']), 1)
        metrics.record({'dbm': None, 'registered': False}, now + 60)
        self.assertIsNone(metrics.series(1, now + 60)['points'][-1]['dbm'])
        for bad in (0, 721):
            with self.assertRaises(ValueError):
                metrics.series(bad)


class CallTests(unittest.TestCase):
    def setUp(self):
        self.cli = Cli()
        calls.configure(self.cli, sms)
        write_config([TARGET])
        self.old = sms._post_bark
        sms._post_bark = record_push
        pushes.clear()
        (DATA / 'panel-calls.json').unlink(missing_ok=True)
        calls._seen_top = None
        self.c = cdr_table()
        self.now = 1795363200.0

    def tearDown(self):
        sms._post_bark = self.old
        self.c.close()

    def fill(self):
        c, t = self.c, self.now
        q = 'Quectel/quectel0-01%08x'
        # 1 answered incoming: two extensions rang, 1001 picked up after 9 s and talked 185 s
        leg(c, 'L1', t - 9000, q % 1, 'PJSIP/1001-00000001', '13901234567', 's', 'Dial', RING, 194, 185, 'ANSWERED')
        leg(c, 'L1', t - 9000, q % 1, 'PJSIP/1002-00000002', '13901234567', 's', 'Dial', RING, 9, 0, 'NO ANSWER')
        # 2 missed incoming, rang 31 s
        leg(c, 'L2', t - 8000, q % 2, 'PJSIP/1001-00000003', '+8613800138000', 's', 'Dial', RING, 31, 0, 'NO ANSWER')
        leg(c, 'L2', t - 8000, q % 2, 'PJSIP/1002-00000004', '+8613800138000', 's', 'Dial', RING, 31, 0, 'NO ANSWER')
        # 3 missed incoming while no extension was registered: Dial fails at once
        leg(c, 'L3', t - 7000, q % 3, '', '02161234567', 's', 'Dial', RING, 0, 0, 'NO ANSWER')
        # 4 blacklisted caller
        leg(c, 'L4', t - 6000, q % 4, '', '95588', 'blocked', 'Hangup', '21', 0, 0, 'NO ANSWER', userfield='blocked')
        # 5-8 outgoing: answered, no answer, busy, modem unavailable
        leg(c, 'L5', t - 5000, 'PJSIP/1002-00000005', q % 5, '1002', '10086', 'Dial', 'Quectel/quectel0/10086,60', 70, 62, 'ANSWERED', context='from-lan')
        leg(c, 'L6', t - 4000, 'PJSIP/1001-00000006', q % 6, '1001', '13901234567', 'Dial', 'Quectel/quectel0/13901234567,60', 22, 0, 'NO ANSWER', context='from-lan')
        leg(c, 'L7', t - 3000, 'PJSIP/1002-00000007', q % 7, '1002', '13700001111', 'Dial', 'Quectel/quectel0/13700001111,60', 4, 0, 'BUSY', context='from-lan')
        leg(c, 'L8', t - 2000, 'PJSIP/1465-00000008', '', '1465', '13800138000', 'Dial', 'Quectel/quectel0/13800138000,60', 0, 0, 'NO ANSWER', context='from-lan')  # shape seen in selftest.sh
        # legs that never touched the modem: SMS hand-off, extension to extension, echo test
        leg(c, 'L9', t - 1000, 'Local/sms@incoming-mobile-00000001;2', '', '10086', 'sms', 'AGI', '/opt/ec20-panel/sms.py,agi', 0, 0, 'ANSWERED')
        leg(c, 'L10', t - 900, 'PJSIP/1001-00000009', 'PJSIP/1002-0000000a', '1001', '1002', 'Dial', 'PJSIP/1002,30', 12, 5, 'ANSWERED', context='from-lan')
        leg(c, 'L11', t - 800, 'PJSIP/1001-0000000b', '', '1001', '600', 'Echo', '', 4, 4, 'ANSWERED', context='from-lan')

    def test_cdr_config(self):
        self.assertIn("columns => calldate, answered, ended, clid, src", calls.CDR_CONF)
        self.assertIn("values => '${CDR(start,u)}','${CDR(answer,u)}','${CDR(end,u)}','${CDR(clid)}'", calls.CDR_CONF)
        self.assertEqual(calls.CDR_CONF.count("'${CDR("), len(calls.CDR_COLUMNS))

    def test_query(self):
        self.assertTrue(calls.enabled())
        self.fill()
        r = calls.query(50, now=self.now)
        items = r['items']
        self.assertEqual([i['id'] for i in items], ['L8', 'L7', 'L6', 'L5', 'L4', 'L3', 'L2', 'L1'])
        self.assertEqual((r['total'], r['has_more'], r['missed_week'], r['enabled']), (8, False, 2, True))
        by = {i['id']: i for i in items}
        self.assertEqual({k: by['L1'][k] for k in ('direction', 'number', 'extension', 'status', 'duration', 'ring', 'device', 'started')},
                         {'direction': 'in', 'number': '13901234567', 'extension': '1001', 'status': 'answered', 'duration': 185, 'ring': 9, 'device': 'quectel0', 'started': self.now - 9000})
        self.assertEqual((by['L2']['status'], by['L2']['ring'], by['L2']['extension']), ('missed', 31, None))
        self.assertEqual((by['L3']['status'], by['L4']['status']), ('missed', 'blocked'))
        self.assertEqual({k: by['L5'][k] for k in ('direction', 'number', 'extension', 'status', 'duration', 'ring')},
                         {'direction': 'out', 'number': '10086', 'extension': '1002', 'status': 'answered', 'duration': 62, 'ring': 8})
        self.assertEqual([by[k]['status'] for k in ('L6', 'L7', 'L8')], ['no_answer', 'busy', 'failed'])
        self.assertEqual([i['id'] for i in calls.query(50, kind='missed', now=self.now)['items']], ['L3', 'L2'])
        self.assertEqual([i['id'] for i in calls.query(50, kind='in', now=self.now)['items']], ['L4', 'L3', 'L2', 'L1'])
        self.assertEqual([i['id'] for i in calls.query(50, kind='out', now=self.now)['items']], ['L8', 'L7', 'L6', 'L5'])
        page = calls.query(3, now=self.now)
        self.assertEqual(([i['id'] for i in page['items']], page['has_more']), (['L8', 'L7', 'L6'], True))
        page = calls.query(3, before=page['items'][-1]['cursor'], now=self.now)
        self.assertEqual(([i['id'] for i in page['items']], page['has_more']), (['L5', 'L4', 'L3'], True))
        page = calls.query(3, before=page['items'][-1]['cursor'], now=self.now)
        self.assertEqual(([i['id'] for i in page['items']], page['has_more']), (['L2', 'L1'], False))
        self.assertEqual(calls.query(50, now=self.now + 8 * 86400)['missed_week'], 0)
        for bad in ({'limit': 0}, {'limit': 201}, {'kind': 'x'}):
            with self.assertRaises(ValueError):
                calls.query(**bad)
        self.assertEqual(calls.delete(['L2', 'nope']), {'deleted': 1})
        self.assertEqual(calls.query(50, now=self.now)['total'], 7)

    def test_deleted_ids_are_reused_by_sqlite(self):
        # Deleting the newest row lets SQLite give its AcctId to the next call; that call must still be announced.
        q = 'Quectel/quectel0-01%08x'
        leg(self.c, 'R1', time.time() - 90, q % 31, '', '13900000001', 's', 'Dial', RING, 0, 0, 'NO ANSWER')
        calls.process_new()                                       # first run: baseline
        leg(self.c, 'R2', time.time() - 60, q % 32, '', '13900000002', 's', 'Dial', RING, 0, 0, 'NO ANSWER')
        calls.process_new()
        self.assertEqual(calls.process_new(), 1)
        self.assertEqual(len(wait_pushes(1)), 1)
        top = self.c.execute('SELECT max(AcctId) FROM cdr').fetchone()[0]
        self.assertEqual(calls.delete(['R2']), {'deleted': 1})
        leg(self.c, 'R3', time.time() - 30, q % 33, '', '13900000003', 's', 'Dial', RING, 0, 0, 'NO ANSWER')
        self.assertEqual(self.c.execute('SELECT max(AcctId) FROM cdr').fetchone()[0], top)   # same id again
        calls.process_new()
        self.assertEqual(calls.process_new(), 1)
        self.assertEqual([p['title'] for p in wait_pushes(2)], ['未接来电 · 13900000002', '未接来电 · 13900000003'])

    def test_notifications(self):
        self.fill()
        self.assertEqual(calls.process_new(), 0)      # first run: history is never announced
        self.assertEqual(calls.process_new(), 0)
        self.assertEqual(wait_pushes(0, 0.2), [])
        q = 'Quectel/quectel0-01%08x'
        leg(self.c, 'N1', time.time() - 40, q % 21, 'PJSIP/1001-00000021', '13912345678', 's', 'Dial', RING, 17, 0, 'NO ANSWER')
        leg(self.c, 'N2', time.time() - 30, q % 22, 'PJSIP/1001-00000022', '13900000000', 's', 'Dial', RING, 30, 25, 'ANSWERED')
        leg(self.c, 'N3', time.time() - 20, q % 23, '', '95588', 'blocked', 'Hangup', '21', 0, 0, 'NO ANSWER', userfield='blocked')
        leg(self.c, 'N4', time.time() - 10, 'Local/sms@incoming-mobile-00000002;2', '', '10086', 'sms', 'AGI', 'x', 0, 0, 'ANSWERED')
        self.assertEqual(calls.process_new(), 0)      # seen this cycle, handled in the next one (all legs written)
        self.assertEqual(calls.process_new(), 3)
        got = wait_pushes(1)
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]['title'], got[0]['group']), ('未接来电 · 13912345678', 'EC20电话'))
        self.assertIn('响铃 17 秒', got[0]['body'])
        self.assertEqual(calls.process_new(), 0)
        self.assertEqual(len(wait_pushes(1, 0.2)), 1)   # never repeated
        # housekeeping: legs that never touched the modem are gone, real calls stay
        left = [r[0] for r in self.c.execute('SELECT DISTINCT linkedid FROM cdr ORDER BY AcctId')]
        self.assertEqual(left, ['L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'L8', 'N1', 'N2', 'N3'])
        # switched off
        self.assertEqual(calls.save_settings({'notify_missed': False}), {'notify_missed': False, 'notify_incoming': False})
        leg(self.c, 'N5', time.time() - 5, q % 25, '', '13912345678', 's', 'Dial', RING, 0, 0, 'NO ANSWER')
        calls.process_new()
        self.assertEqual(calls.process_new(), 1)
        self.assertEqual(len(wait_pushes(2, 0.3)), 1)

    def test_incoming_event(self):
        ring = {'Event': 'Newchannel', 'Channel': 'Quectel/quectel0-0100000001', 'ChannelState': '4', 'ChannelStateDesc': 'Ring',
                'CallerIDNum': '13912345678', 'Context': 'incoming-mobile', 'Exten': 's'}
        self.assertTrue(calls.handle_event(ring))
        self.assertEqual(wait_pushes(0, 0.2), [])       # off by default
        calls.save_settings({'notify_incoming': True})
        self.assertTrue(calls.handle_event(ring))
        self.assertEqual(wait_pushes(1)[0]['title'], '来电 · 13912345678')
        for other in ({**ring, 'ChannelState': '0'}, {**ring, 'Channel': 'PJSIP/1001-00000001'}, {**ring, 'Event': 'Hangup'},
                      {'Event': 'Newchannel', 'Channel': 'Local/sms@incoming-mobile-00000001;2', 'ChannelState': '4'}):
            self.assertFalse(calls.handle_event(other))
        self.assertEqual(len(wait_pushes(2, 0.2)), 1)

    def test_settings_validation(self):
        self.assertEqual(calls.settings(), {'notify_missed': True, 'notify_incoming': False})
        for bad in ({}, {'notify_missed': 1}, {'other': True}, [], None):
            with self.assertRaises(ValueError):
                calls.save_settings(bad)
        self.assertEqual(calls.settings(), {'notify_missed': True, 'notify_incoming': False})

    def test_blacklist(self):
        self.assertEqual(calls.blacklist(), {'numbers': []})
        self.assertEqual(calls.block('+8613800138000'), '13800138000')
        self.assertEqual(sorted(k.rsplit('/', 1)[1] for k in self.cli.db), ['+8613800138000', '008613800138000', '13800138000', '8613800138000'])
        self.assertEqual(calls.block('95588'), '95588')
        self.assertEqual(calls.block('8613800138000'), '13800138000')
        listed = calls.blacklist()['numbers']
        self.assertEqual(sorted(n['number'] for n in listed), ['13800138000', '95588'])
        self.assertTrue(all(n['added'] > 1700000000 for n in listed))
        self.assertEqual(calls.unblock('13800138000'), '13800138000')
        self.assertEqual([n['number'] for n in calls.blacklist()['numbers']], ['95588'])
        for bad in ('', '12', 'abc', '138 0013 8000', '1' * 21, '13800138000;database del x y', '+86 138'):
            with self.assertRaises(ValueError):
                calls.block(bad)
        self.assertEqual(len(self.cli.db), 1)


class EsimTests(unittest.TestCase):
    def setUp(self):
        self.state = DATA / 'fake-euicc.json'
        self.state.write_text(json.dumps({'euicc': True, 'eid': '89049032000001000000001234567890', 'seq': 10, 'next': 3, 'notifications': [], 'profiles': [
            {'iccid': '89860012345678901232', 'isdpAid': 'A1', 'profileState': 'enabled', 'profileNickname': '主号', 'serviceProviderName': 'China Mobile', 'profileName': 'CMCC', 'profileClass': 'operational'},
            {'iccid': '89852000001234567890', 'isdpAid': 'A2', 'profileState': 'disabled', 'profileNickname': None, 'serviceProviderName': 'Demo', 'profileName': 'Travel', 'profileClass': 'operational'}]}))
        self.old = esim.LPAC, modem.available
        esim.LPAC = [sys.executable, str(BACKEND / 'fixtures' / 'fake_lpac.py'), '--state', str(self.state)]
        modem.available = lambda device=None: True
        esim._cache = {}

    def tearDown(self):
        esim.LPAC, modem.available = self.old

    def test_status_and_actions(self):
        s = esim.status()
        self.assertEqual((s['supported'], s['present'], s['eid'], len(s['profiles']), s['notifications']), (True, True, '89049032000001000000001234567890', 2, []))
        self.assertEqual(s['profiles'][0], {'iccid': '89860012345678901232', 'state': 'enabled', 'nickname': '主号', 'provider': 'China Mobile', 'name': 'CMCC', 'cls': 'operational'})
        self.assertIs(esim.status(), s)                          # cached
        esim.profile('enable', '89852000001234567890')
        s = esim.status()
        self.assertEqual([p['state'] for p in s['profiles']], ['disabled', 'enabled'])
        self.assertEqual([n['operation'] for n in s['notifications']], ['disable', 'enable'])
        with self.assertRaises(esim.EsimError) as failure:
            esim.profile('delete', '89852000001234567890')       # enabled profiles cannot be deleted
        self.assertIn('先停用', str(failure.exception))
        esim.profile('nickname', '89860012345678901232', '备用卡')
        self.assertEqual(esim.status()['profiles'][0]['nickname'], '备用卡')
        esim.profile('delete', '89860012345678901232')
        self.assertEqual(len(esim.status()['profiles']), 1)
        esim.download('LPA:1$rsp.example.com$QR-G-5C-1LS-1W1Z9P7')
        s = esim.status()
        self.assertEqual((len(s['profiles']), s['profiles'][-1]['state'], s['notifications'][-1]['operation']), (2, 'disabled', 'install'))
        with self.assertRaises(esim.EsimError):
            esim.download('LPA:1$rsp.example.com$invalid')
        first = s['notifications'][0]['seq']
        esim.notifications('process', first)
        self.assertNotIn(first, [n['seq'] for n in esim.status()['notifications']])
        esim.notifications('remove')
        self.assertEqual(esim.status()['notifications'], [])

    def test_validation(self):
        for call in (lambda: esim.profile('enable', '123'), lambda: esim.profile('purge', '89860012345678901232'), lambda: esim.profile('enable', None),
                     lambda: esim.profile('nickname', '89860012345678901232', 'x' * 65), lambda: esim.profile('nickname', '89860012345678901232', None),
                     lambda: esim.download('rsp.example.com'), lambda: esim.download('LPA:1$a b$c'), lambda: esim.download('LPA:1$rsp.example.com$X', 'bad code'),
                     lambda: esim.download(None), lambda: esim.notifications('purge'), lambda: esim.notifications('remove', '5'), lambda: esim.notifications('remove', True)):
            with self.assertRaises(ValueError):
                call()

    def test_ordinary_sim_and_unsupported(self):
        self.state.write_text('{"euicc": false}')
        s = esim.status()
        self.assertEqual((s['supported'], s['present'], s['profiles']), (True, False, []))
        self.assertIn('没有检测到 eUICC', s['message'])
        with self.assertRaises(esim.EsimError):
            esim.profile('enable', '89860012345678901232')
        modem.available = lambda device=None: False
        self.assertEqual(esim.status()['supported'], False)
        modem.available = lambda device=None: True
        esim.LPAC = None
        self.assertEqual(esim.status(), {'supported': False, 'reason': '镜像内没有 lpac'})


class ConfigTests(unittest.TestCase):
    def test_generated_asterisk_config(self):
        (ETC / 'modules.conf').write_text('[modules]\nautoload=no\nload=pbx_config.so\nload=chan_quectel.so\n\nload=func_callerid.so\n')
        items = [{'number': '1001', 'name': 'a', 'password': 'p'}, {'number': '1002', 'name': 'b', 'password': 'q'}]
        server.sync_incoming(items)
        plan = (ETC / 'extensions.conf').read_text()
        self.assertIn('[incoming-mobile]\nexten => s,1,Dial(PJSIP/1001&PJSIP/1002,45)\n same => n,Hangup()\nexten => sms,1,AGI(/opt/ec20-panel/sms.py,agi)', plan)
        self.assertNotIn('DB_EXISTS', plan)             # no func_db, no blacklist check
        server.ensure_asterisk_config()
        modules = (ETC / 'modules.conf').read_text()
        self.assertTrue(modules.endswith('load=func_callerid.so\nload=func_cdr.so\nload=func_db.so\nload=cdr_sqlite3_custom.so\n'))
        self.assertEqual((ETC / 'cdr.conf').read_text(), '[general]\nenable=yes\nunanswered=yes\n')
        self.assertEqual((ETC / 'cdr_sqlite3_custom.conf').read_text(), calls.CDR_CONF)
        stamps = [(ETC / n).stat().st_mtime_ns for n in ('modules.conf', 'cdr.conf', 'cdr_sqlite3_custom.conf')]
        server.ensure_asterisk_config()                 # second run changes nothing
        self.assertEqual(stamps, [(ETC / n).stat().st_mtime_ns for n in ('modules.conf', 'cdr.conf', 'cdr_sqlite3_custom.conf')])
        server.sync_incoming(items)
        plan = (ETC / 'extensions.conf').read_text()
        self.assertIn('[incoming-mobile]\nexten => s,1,GotoIf($[${DB_EXISTS(ec20-blacklist/${CALLERID(num)})}]?blocked,1)\n same => n,Dial(PJSIP/1001&PJSIP/1002,45)\n same => n,Hangup()\n'
                      'exten => blocked,1,Set(CDR(userfield)=blocked)\n same => n,Hangup(21)\n'
                      'exten => sms,1,AGI(/opt/ec20-panel/sms.py,agi)\n same => n,Hangup()\nexten => report,1,Hangup()\nexten => ussd,1,Hangup()\n', plan)
        self.assertIn('exten => _X.,1,Dial(Quectel/quectel0/${EXTEN},60)', plan)
        server.sync_incoming([])
        self.assertIn('?blocked,1)\n same => n,Hangup()\n same => n,Hangup()\n', (ETC / 'extensions.conf').read_text())


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (DATA / 'panel-pjsip-base.conf').write_text('[transport-udp]\ntype=transport\nprotocol=udp\nbind=0.0.0.0:5060\n')
        (ETC / 'pjsip.conf').write_text('[transport-udp]\ntype=transport\n')
        (DATA / 'panel-extensions.json').write_text(json.dumps([{'number': '1001', 'name': 'a', 'password': 'seed-password-1001'}]))
        write_config([])
        sms.init()
        metrics.init()
        server.AUTH = {'username': 'admin', 'password': PASSWORD}
        cls.cli = Cli()
        server.cli = cls.cli
        diagnostics.configure(cls.cli, sms)
        calls.configure(cls.cli, sms)
        panelapi.configure(cli=cls.cli, load=server.load, persist=server.persist, lock=server.LOCK, auth=server.AUTH,
                           change_password=server.change_panel_password, sms=sms, diagnostics=diagnostics, eventlog=eventlog,
                           modem=modem, calls=calls, metrics=metrics, esim=esim, modems=modems, apply_modems=server.apply_modems)
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), panelapi.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        panelapi.SESSIONS, panelapi.THROTTLE, panelapi.CACHE, panelapi.DEV = panelapi.Sessions(), panelapi.Throttle(), panelapi.Cache(), False
        diagnostics._cache = {}
        self.cli.overrides.clear()
        self.cli.db.clear()
        self.old = modem.exchange, modem.available, esim.LPAC
        modem.exchange, modem.available, modem._cache, esim._cache = fake_exchange, lambda device=None: True, {}, {}
        modem._jobs, modem._scans, modem._selection = {}, {}, {}
        sent_at.clear()
        replies.clear()
        state = DATA / 'fake-euicc.json'
        state.write_text(json.dumps({'euicc': True, 'eid': '8904', 'seq': 1, 'next': 1, 'notifications': [], 'profiles': [
            {'iccid': '89860012345678901232', 'isdpAid': 'A1', 'profileState': 'enabled', 'profileNickname': None, 'serviceProviderName': 'CM', 'profileName': 'CMCC', 'profileClass': 'operational'},
            {'iccid': '89852000001234567890', 'isdpAid': 'A2', 'profileState': 'disabled', 'profileNickname': None, 'serviceProviderName': 'Demo', 'profileName': 'Travel', 'profileClass': 'operational'}]}))
        esim.LPAC = [sys.executable, str(BACKEND / 'fixtures' / 'fake_lpac.py'), '--state', str(state)]
        (DATA / 'panel-calls.json').unlink(missing_ok=True)
        self.c = Client(self.port)
        self.c.login()

    def tearDown(self):
        settle()
        modem.exchange, modem.available, esim.LPAC = self.old

    def test_auth_and_csrf(self):
        anon = Client(self.port)
        for path in ('/api/calls', '/api/blacklist', '/api/cellular', '/api/signal', '/api/esim', '/api/sms/export.csv', '/api/network'):
            self.assertEqual(anon.call('GET', path, auth=False)[0], 401, path)
        posts = {'/api/calls/settings': {'notify_missed': False}, '/api/calls/delete': {'ids': ['x']}, '/api/blacklist/add': {'number': '13800138000'},
                 '/api/blacklist/delete': {'number': '13800138000'}, '/api/esim/profile': {'action': 'disable', 'iccid': '89860012345678901232'},
                 '/api/esim/download': {'activation': 'LPA:1$a.example.com$X'}, '/api/esim/notifications': {'action': 'remove'},
                 '/api/network/scan': {}, '/api/network/select': {'rat': '4g'}, '/api/network/data': {'enabled': True}, '/api/modem/at': {'command': 'AT+CFUN=1,1'}}
        for path, body in posts.items():
            self.assertEqual(anon.call('POST', path, body, auth=False, csrf=False)[0], 401, path)
            self.assertEqual(self.c.call('POST', path, body, csrf=False)[0], 403, path)
            self.assertEqual(self.c.call('POST', path, body, headers={'Origin': 'https://evil.example'})[0], 403, path)
        self.assertEqual(self.cli.db, {})
        self.assertEqual((sent_at, modem._jobs), ([], {}))
        self.assertEqual(calls.settings()['notify_missed'], True)
        self.assertEqual(esim.status(fresh=True)['profiles'][0]['state'], 'enabled')

    def test_calls_and_blacklist(self):
        c = cdr_table()
        now = time.time()
        leg(c, 'H1', now - 600, 'Quectel/quectel0-0100000001', 'PJSIP/1001-00000001', '13901234567', 's', 'Dial', RING, 40, 30, 'ANSWERED')
        leg(c, 'H2', now - 300, 'Quectel/quectel0-0100000002', '', '+8613800138000', 's', 'Dial', RING, 0, 0, 'NO ANSWER')
        c.close()
        s, _, b = self.c.call_json('GET', '/api/calls')
        self.assertEqual((s, [i['id'] for i in b['items']], b['missed_week'], b['settings']), (200, ['H2', 'H1'], 1, {'notify_missed': True, 'notify_incoming': False}))
        s, _, b = self.c.call_json('GET', '/api/calls?kind=missed&limit=1')
        self.assertEqual((s, [i['id'] for i in b['items']]), (200, ['H2']))
        self.assertEqual(self.c.call_json('GET', '/api/calls?kind=bad')[0], 400)
        self.assertEqual(self.c.call_json('GET', '/api/calls?limit=abc')[0], 400)
        s, _, b = self.c.call_json('POST', '/api/calls/settings', {'notify_incoming': True})
        self.assertEqual((s, b), (200, {'notify_missed': True, 'notify_incoming': True}))
        self.assertEqual(self.c.call_json('POST', '/api/calls/settings', {'notify_incoming': 'yes'})[0], 400)
        for bad in ({}, {'ids': []}, {'ids': ['x'] * 101}, {'ids': [1]}):
            self.assertEqual(self.c.call_json('POST', '/api/calls/delete', bad)[0], 400)
        s, _, b = self.c.call_json('POST', '/api/calls/delete', {'ids': ['H1']})
        self.assertEqual((s, b), (200, {'deleted': 1}))
        self.assertEqual([i['id'] for i in self.c.call_json('GET', '/api/calls')[2]['items']], ['H2'])
        s, _, b = self.c.call_json('POST', '/api/blacklist/add', {'number': '+8613800138000'})
        self.assertEqual((s, b['number'], [n['number'] for n in b['numbers']]), (200, '13800138000', ['13800138000']))
        self.assertEqual(self.c.call_json('POST', '/api/blacklist/add', {'number': 'x; database del'})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/blacklist/add', {'number': 5})[0], 400)
        self.assertEqual([n['number'] for n in self.c.call_json('GET', '/api/blacklist')[2]['numbers']], ['13800138000'])
        s, _, b = self.c.call_json('POST', '/api/blacklist/delete', {'number': '13800138000'})
        self.assertEqual((s, b['numbers']), (200, []))
        self.cli.overrides['database show ec20-blacklist'] = None
        self.cli.__class__.__call__, saved = (lambda self_, command: (_ for _ in ()).throw(RuntimeError('down'))), self.cli.__class__.__call__
        try:
            self.assertEqual(self.c.call_json('GET', '/api/blacklist')[0], 503)
        finally:
            self.cli.__class__.__call__ = saved

    def test_cellular_signal_sms(self):
        s, _, b = self.c.call_json('GET', '/api/cellular')
        self.assertEqual((s, b['available'], b['network']['band'], b['signal']['rsrp'], b['ims']['volte']), (200, True, 'LTE BAND 3', -103, True))
        modem.available = lambda device=None: False
        s, _, b = self.c.call_json('GET', '/api/cellular?fresh=1')
        self.assertEqual((s, b['available']), (200, False))
        with metrics.connect() as c:
            c.execute('DELETE FROM samples')
        metrics.record({'dbm': -61, 'rsrp': -97, 'rsrq': -11, 'sinr': 9, 'registered': True})
        s, _, b = self.c.call_json('GET', '/api/signal?hours=1')
        self.assertEqual((s, len(b['points']), b['points'][0]['rsrp']), (200, 1, -97))
        self.assertEqual(self.c.call_json('GET', '/api/signal?hours=0')[0], 400)
        with sms.connect() as c:
            c.execute('DELETE FROM messages')
        sms.incoming('95588', '【示例银行】验证码 483920，请勿泄露。', 'h1')
        sms.incoming('+8613800138000', '=HYPERLINK("http://x")', 'h2')
        s, _, b = self.c.call_json('GET', '/api/sms/messages?number=95588')
        self.assertEqual((s, b['messages'][0]['code']), (200, '483920'))
        s, h, raw = self.c.call('GET', '/api/sms/export.csv')
        text = raw.decode('utf-8')
        self.assertEqual((s, h['content-type'], text[0]), (200, 'text/csv; charset=utf-8', '\ufeff'))
        self.assertIn('attachment; filename="ec20-sms.csv"', h['content-disposition'])
        lines = text.splitlines()
        self.assertEqual(lines[0], '\ufeff时间（北京时间）,方向,号码,内容,状态,说明')
        self.assertEqual(len(lines), 3)
        self.assertIn(",收到,95588,【示例银行】验证码 483920，请勿泄露。,received,", lines[1])
        self.assertIn(""",收到,'+8613800138000,"'=HYPERLINK(""http://x"")",received,""", lines[2])   # formulas stay text

    def test_network(self):
        s, _, b = self.c.call_json('GET', '/api/network')
        self.assertEqual((s, b['available'], b['mode'], b['rat'], b['roaming'], b['data']['active'], b['job'], b['scan']), (200, True, 'auto', 'auto', 'auto', False, None, None))
        replies.update({'AT+QCFG="nwscanmode",3,1': '', 'AT+CGACT=1,1': '', 'AT+QCFG="nwscanmode"': '+QCFG: "nwscanmode",3'})
        s, _, b = self.c.call_json('POST', '/api/network/select', {'rat': '4g'})
        self.assertEqual((s, b['job']['kind']), (202, 'select'))
        self.assertEqual(settle()['state'], 'done')
        s, _, b = self.c.call_json('GET', '/api/network')         # read again once the job is over, without ?fresh=1
        self.assertEqual((b['rat'], b['job']['state'], b['job']['message']), ('4g', 'done', '设置已写入模组'))
        self.assertEqual(self.c.call_json('POST', '/api/network/select', {'rat': 'lte'})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/network/data', {'enabled': 'yes'})[0], 400)
        s, _, b = self.c.call_json('POST', '/api/network/data', {'enabled': True})
        self.assertEqual((s, b['job']['kind'], settle()['state'], 'AT+CGACT=1,1' in sent_at), (202, 'data', 'done', True))
        gate.clear()
        try:
            s, _, b = self.c.call_json('POST', '/api/network/scan', {})
            self.assertEqual((s, b['job']['state'], b['rat']), (202, 'running', '4g'))
            s, _, b = self.c.call_json('POST', '/api/network/select', {'rat': 'auto'})
            self.assertEqual((s, '正在扫描或切换网络' in b['error']), (409, True))
            # lpac shares the port: the eSIM page says so instead of waiting for the scan
            self.assertEqual(self.c.call_json('GET', '/api/esim')[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/esim/notifications', {'action': 'process'})[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel0', 'data': 3, 'side': 2})[0], 409)
            self.assertTrue(modem.running('quectel0'))
        finally:
            gate.set()
        self.assertEqual(settle()['state'], 'done')
        self.assertEqual(len(self.c.call_json('GET', '/api/network')[2]['scan']['operators']), 4)
        # never while the modem is in use, or while that cannot be told
        sent_at.clear()
        for override in ('2 active channels\n', 'garbage'):
            self.cli.overrides['core show channels count'] = override
            for path, body in (('/api/network/scan', {}), ('/api/network/select', {'operator': 'auto'}), ('/api/network/data', {'enabled': False})):
                s, _, b = self.c.call_json('POST', path, body)
                self.assertEqual((s, '暂不能调整网络' in b['error']), (409, True), path)
        self.assertEqual(sent_at, [])
        modem.available = lambda device=None: False
        self.assertEqual(self.c.call_json('GET', '/api/network?fresh=1')[2]['available'], False)

    def test_console(self):
        s, _, b = self.c.call_json('POST', '/api/modem/at', {'command': 'AT+QCSQ'})
        self.assertEqual((s, b['lines'], b['ok']), (200, ['+QCSQ: "LTE",-62,-102,66,-18', 'OK'], True))
        self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+NOSUCH'})[2]['lines'], ['ERROR'])
        for body in ({'command': 'AT+QPOWD'}, {'command': 'AT+COPS=?'}, {'command': 'reboot'}, {}, {'command': 'AT+CSQ', 'timeout': 600}):
            self.assertEqual(self.c.call_json('POST', '/api/modem/at', body)[0], 400, body)
        self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CSQ', 'device': 'quectel7'})[0], 400)
        # during a call only plain queries are sent
        self.cli.overrides['core show channels count'] = '2 active channels\n'
        sent_at.clear()
        self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CPIN?'})[0], 200)
        s, _, b = self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CFUN=1,1'})
        self.assertEqual((s, '只能发查询命令' in b['error']), (409, True))
        self.assertEqual(sent_at, ['AT+CPIN?'])
        self.cli.overrides.clear()
        modem.available = lambda device=None: False
        self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CSQ'})[0], 409)

    def test_maintenance_requires_known_idle_queues_and_exclusive_lock(self):
        change = {'action': 'enable', 'iccid': '89852000001234567890'}
        state = fixture('device-state.txt')
        for field, value in (('Calls/Channels', '?'), ('Tasks in queue', '1'), ('Commands in queue', '1'), ('State', 'Unknown'), ('State', 'SMS')):
            self.cli.overrides['quectel show device state quectel0'] = '\n'.join(
                field + ' : ' + value if line.strip().startswith(field) else line for line in state.splitlines())
            self.assertEqual(self.c.call_json('POST', '/api/esim/profile', change)[0], 409, field)
            self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel0', 'side': 3})[0], 409, field)
        for partial in (state.replace('Device ', 'Missing '), state.replace('quectel0', 'quectel1'),
                        'Tasks in queue : 1\n' + state, state.replace('Voice ', 'Missing '), 'SMS : No\n' + state):
            self.cli.overrides['quectel show device state quectel0'] = partial
            self.assertEqual(self.c.call_json('POST', '/api/network/scan', {})[0], 409)
        self.cli.overrides.clear()
        with (DATA / 'ec20-repair.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.c.call_json('GET', '/api/esim?fresh=1')[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CPIN?'})[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/esim/profile', change)[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/sms/send', {'number': '10086', 'body': 'YE', 'id': 'b' * 32})[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel0', 'side': 3})[0], 409)
            self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CMEE=1'})[0], 409)
        self.cli.overrides['core show channels count'] = '1 active channel'
        self.assertEqual(self.c.call_json('POST', '/api/modem/at', {'command': 'AT+CMEE=1?'})[0], 409)
        self.assertEqual(sent_at, [])
        self.assertEqual(esim.status(fresh=True)['profiles'][1]['state'], 'disabled')

    def test_esim(self):
        s, _, b = self.c.call_json('GET', '/api/esim')
        self.assertEqual((s, b['supported'], b['present'], len(b['profiles'])), (200, True, True, 2))
        s, _, b = self.c.call_json('POST', '/api/esim/profile', {'action': 'enable', 'iccid': '89852000001234567890'})
        self.assertEqual((s, b['ok']), (200, True))
        self.assertEqual([p['state'] for p in self.c.call_json('GET', '/api/esim')[2]['profiles']], ['disabled', 'enabled'])
        s, _, b = self.c.call_json('POST', '/api/esim/profile', {'action': 'delete', 'iccid': '89852000001234567890'})
        self.assertEqual(s, 409)
        self.assertIn('先停用', b['error'])
        self.assertEqual(self.c.call_json('POST', '/api/esim/profile', {'action': 'enable', 'iccid': 'x'})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/esim/download', {'activation': 'LPA:1$rsp.example.com$ABC-123'})[0], 200)
        self.assertEqual(self.c.call_json('POST', '/api/esim/download', {'activation': 'nope'})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/esim/notifications', {'action': 'process'})[0], 200)
        self.assertEqual(self.c.call_json('GET', '/api/esim?fresh=1')[2]['notifications'], [])
        # never during a call, and not while the call state cannot be read
        self.cli.overrides['core show channels count'] = '2 active channels\n'
        s, _, b = self.c.call_json('POST', '/api/esim/profile', {'action': 'disable', 'iccid': '89852000001234567890'})
        self.assertEqual(s, 409)
        self.assertIn('通话', b['error'])
        self.cli.overrides['core show channels count'] = 'garbage'
        self.assertEqual(self.c.call_json('POST', '/api/esim/profile', {'action': 'disable', 'iccid': '89852000001234567890'})[0], 409)
        self.cli.overrides.clear()
        self.assertEqual(esim.status(fresh=True)['profiles'][1]['state'], 'enabled')


if __name__ == '__main__':
    unittest.main()
