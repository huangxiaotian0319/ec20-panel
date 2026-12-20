#!/usr/bin/env python3
"""Local dev server for the EC20 panel backend: real modules, fake hardware.

Usage: python3 backend/dev_server.py [--port 18081] [--reset]

Data lives in backend/.devdata/ (re-seeded when missing or with --reset).
The fake CLI is driven by the scenario name in .devdata/scenario
(healthy | call | unregistered | offline; default healthy).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ['EC20_PANEL_DEV'] = '1'

BACKEND = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))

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
import sqlite3

sys.path.insert(0, str(BACKEND / 'fixtures'))
import fakeusb

DEV = Path(os.environ.get('EC20_DEV_DATA') or BACKEND / '.devdata')
ETC = DEV / 'etc'
DB = DEV / 'data'
SCENARIO_PATH = DEV / 'scenario'
SCENARIOS = ('healthy', 'call', 'unregistered', 'offline')
FIXTURES = BACKEND / 'fixtures'
PANEL_USER = 'admin'
PANEL_PASSWORD = 'ec20-dev-password'
BARK_IPHONE = 'https://api.day.app/DEVKEY0000000000000001'
BARK_IPAD = 'https://api.day.app/DEVKEY0000000000000002'


def fixture(name):
    return (FIXTURES / name).read_text()


def scenario():
    try:
        name = SCENARIO_PATH.read_text().strip()
    except OSError:
        name = ''
    return name if name in SCENARIOS else 'healthy'


def set_field(text, key, value):
    return re.sub(r'(?m)^(\s*' + re.escape(key) + r'\s*:\s*).+$',
                  lambda m: m.group(1) + value, text, count=1)


DEVICE_BASE = fixture('device-state.txt')
DEVICE_CALL = set_field(set_field(set_field(DEVICE_BASE, 'State', 'Active'),
                                  'Calls/Channels', '1'), 'Active', '1')
DEVICE_UNREG = set_field(set_field(set_field(DEVICE_BASE, 'State', 'GSM not registered'),
                                   'GSM Registration Status', 'Not registered, but searching'),
                         'RSSI', '9, -95 dBm')
DEVICE_CFUN = set_field(DEVICE_BASE, 'State', 'Not connected')


def device_text(text, name):
    """The state of another modem than the first: its own identifiers, operator and signal."""
    if name == 'quectel0':
        return text
    n = name[7:]
    for key, value in (('Device', name), ('IMEI', '86000000000000' + str(int(n) + 1)), ('IMSI', '46001000000000' + str(int(n) + 1)),
                       ('Provider Name', 'CHINA UNICOM'), ('RSSI', '19, -75 dBm'), ('Cell ID', '5A6B70' + n), ('Location area code', '7D0' + n)):
        text = set_field(text, key, value)
    return text

EP_REGISTERED = fixture('endpoints-registered.txt')
EP_IDLE = fixture('endpoints-idle.txt')
EP_HEALTHY = re.sub(r'(Endpoint:\s+1002/1002\s+)In use(\s+)\d+ of inf',
                    lambda m: m.group(1) + 'Not in use' + m.group(2) + '0 of inf',
                    EP_REGISTERED)
EP_HEALTHY = '\n'.join(line for line in EP_HEALTHY.splitlines()
                       if 'Channel:' not in line and 'Exten:' not in line)

CONTACTS = ('  Contact:  1001/sip:1001@192.168.1.50:5060                a1b2c3d4e5 Avail         9.8\n'
            '  Contact:  1002/sip:1002@[240e:3b7:1234::99]:40000        f6e5d4c3b2 Avail        14.2\n')
CH_IDLE = fixture('channels-idle.txt')
CH_CALL = fixture('channels-concise-call.txt')


class FakeCLI:
    """Answers `asterisk -rx`/`quectel` commands from fixtures, driven by .devdata/scenario."""

    def __init__(self):
        self.cfun_until = {}

    def __call__(self, command):
        name = scenario()
        if name == 'offline':
            raise RuntimeError('Asterisk 暂未就绪，请稍后刷新')
        if re.fullmatch(r'quectel restart gracefully quectel[0-9]', command):
            self.repair(command.split()[-1])
            return ''
        if command in ('module reload res_pjsip.so', 'dialplan reload', 'quectel reload gracefully'):
            return ''
        if command.startswith('database '):
            return self._astdb(command.split())
        return self._answer(command, name)

    def _astdb(self, words):
        """`database put|del|show` against a JSON file, printed the way Asterisk prints it."""
        path = DB / 'astdb.json'
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        if words[1] == 'put':
            data['/%s/%s' % (words[2], words[3])] = words[4]
        elif words[1] == 'del':
            data.pop('/%s/%s' % (words[2], words[3]), None)
        else:
            rows = ['%-50s: %-25s' % (k, v) for k, v in sorted(data.items()) if k.startswith('/' + words[2] + '/')]
            return '\n'.join(rows + ['%d results found.' % len(rows)])
        path.write_text(json.dumps(data))
        return 'Updated database successfully' if words[1] == 'put' else 'Database entry removed.'

    def repair(self, device, reboot=False):
        name = scenario()
        if name == 'unregistered':
            timer = threading.Timer(8.0, lambda: SCENARIO_PATH.write_text('healthy\n'))
            timer.daemon = True
            timer.start()
        elif name == 'healthy' and reboot:
            self.cfun_until[device] = time.monotonic() + 20.0

    def _answer(self, command, name):
        if command.startswith('quectel show device state quectel'):
            device = command.rsplit(' ', 1)[1]
            if device not in modems.ids():
                return 'Device ' + device + ' not found'
            if time.monotonic() < self.cfun_until.get(device, 0):
                return device_text(DEVICE_CFUN, device)
            # the scenarios describe the first modem; the others stay as they are
            if device == 'quectel0' and name == 'unregistered':
                return DEVICE_UNREG
            return device_text(DEVICE_CALL if name == 'call' and device == 'quectel0' else DEVICE_BASE, device)
        if command == 'pjsip show endpoints':
            return {'call': EP_REGISTERED, 'unregistered': EP_IDLE}.get(name, EP_HEALTHY)
        if command == 'core show channels concise':
            return CH_CALL if name == 'call' else ''
        if command == 'core show channels count':
            return '2 active channels\n' if name == 'call' else '0 active channels\n'
        if command == 'pjsip show contacts':
            return CONTACTS if name in ('healthy', 'call') else ''
        if command == 'quectel show devices':
            head, row = fixture('devices.txt').splitlines()[:2]
            return '\n'.join([head] + [row.replace('quectel0', d) for d in modems.ids()]) + '\n'
        if command == 'core show channels':
            return CH_CALL if name == 'call' else CH_IDLE
        if command == 'core show version':
            return fixture('version.txt')
        if command == 'core show uptime seconds':
            return fixture('uptime.txt')
        return ''


_real_probe = diagnostics.probe


def probe(device='quectel0'):
    result = _real_probe(device)
    online = scenario() != 'offline'
    result['usb_audio'] = online
    result['usb_control'] = online
    return result


diagnostics.probe = probe


class FakeAMI:
    """Records AMI actions; accepts every send and schedules the delivery report."""

    sent = []

    def __init__(self, *args, **kwargs):
        self._fields = {}

    def write(self, fields):
        self._fields = dict(fields)
        FakeAMI.sent.append(dict(fields))
        ident = fields.get('Payload') or fields.get('ActionID')
        if ident:
            timer = threading.Timer(3.0, lambda: sms.report(
                {'Payload': ident, 'Success': '1', 'Type': '0'}))
            timer.daemon = True
            timer.start()

    def read(self):
        return {'ActionID': self._fields.get('ActionID', ''), 'Response': 'Success'}

    def close(self):
        pass


AT_HEALTHY = {
    'AT+QNWINFO': '+QNWINFO: "FDD LTE","46000","LTE BAND 3",1300',
    'AT+QENG="servingcell"': '+QENG: "servingcell","NOCONN","LTE","FDD",460,00,2B3C40D,110,1300,3,5,5,4E21,-98,-11,-63,12,33',
    'AT+QCSQ': '+QCSQ: "LTE",-63,-98,160,-11',
    'AT+QSPN': '+QSPN: "CHINA MOBILE","CMCC","CMCC",0,"46000"',
    'AT+QCCID': '+QCCID: 89860012345678901232',
    'AT+CPIN?': '+CPIN: READY',
    'AT+QSIMSTAT?': '+QSIMSTAT: 0,1',
    'AT+QCFG="ims"': '+QCFG: "ims",1,1',
    'AT+QCFG="nwscanmode"': '+QCFG: "nwscanmode",0',
    'AT+CGDCONT?': '+CGDCONT: 1,"IPV4V6","cmnet","0.0.0.0",0,0,0,0\r\n+CGDCONT: 5,"IPV4V6","ims","0.0.0.0",0,0,0,0',
    'AT+CGACT?': '+CGACT: 1,0\r\n+CGACT: 5,1',
    'AT+QTEMP': '+QTEMP: 35,33,31',
    'AT+QGMR': 'EC20CEFAGR08A03M4G',
}
AT_SEARCHING = {**AT_HEALTHY, 'AT+QNWINFO': '+QNWINFO: No Service', 'AT+QENG="servingcell"': '+QENG: "servingcell","SEARCH"',
                'AT+QCSQ': '+QCSQ: "NOSERVICE"', 'AT+QCFG="ims"': '+QCFG: "ims",1,0', 'AT+CGACT?': '+CGACT: 1,0\r\n+CGACT: 5,0'}


AT_SECOND = {**AT_HEALTHY, 'AT+QNWINFO': '+QNWINFO: "FDD LTE","46001","LTE BAND 1",350',
             'AT+QENG="servingcell"': '+QENG: "servingcell","NOCONN","LTE","FDD",460,01,5A6B701,287,350,1,5,5,7D01,-110,-13,-79,4,21',
             'AT+QCSQ': '+QCSQ: "LTE",-79,-110,120,-13', 'AT+QSPN': '+QSPN: "CHINA UNICOM","UNICOM","UNICOM",0,"46001"',
             'AT+QCCID': '+QCCID: 89860112345678905678', 'AT+CGDCONT?': '+CGDCONT: 1,"IPV4V6","3gnet","0.0.0.0",0,0,0,0\r\n+CGDCONT: 5,"IPV4V6","ims","0.0.0.0",0,0,0,0',
             'AT+QTEMP': '+QTEMP: 41,39,38'}


NETWORKS = '+COPS: (2,"CHINA MOBILE","CMCC","46000",7),(1,"CHN-UNICOM","UNICOM","46001",7),(3,"CHN-CT","CT","46011",7),(1,"CHINA MOBILE","CMCC","46000",0),,(0-4),(0-2)'
NAMES = {'46000': 'CHINA MOBILE', '46001': 'CHN-UNICOM'}
network_state = {}    # per modem: what the network selection and the data switch wrote


def fake_network(command, device, searching):
    """The settings the panel writes through the spare port. Returns None for a command that is not one of them."""
    first = device in (None, 'quectel0')
    state = network_state.setdefault(device or 'quectel0', {'plmn': None, 'act': 7, 'scan': 0, 'roam': 255, 'data': False})
    if command == 'AT+COPS=?':
        time.sleep(4)          # a real scan takes one to three minutes
        return NETWORKS
    if command == 'AT+COPS=0':
        state['plmn'] = None
        return ''
    chosen = re.fullmatch(r'AT\+COPS=1,2,"(\d+)"(?:,(\d))?', command)
    if chosen:
        time.sleep(1.5)
        if chosen[1] not in NAMES:    # China Telecom refuses this card
            return '+CME ERROR: 30'
        state.update(plmn=chosen[1], act=int(chosen[2] or 7))
        return ''
    written = re.fullmatch(r'AT\+QCFG="(nwscanmode|roamservice)",(\d+),1', command)
    if written:
        state['scan' if written[1] == 'nwscanmode' else 'roam'] = int(written[2])
        return ''
    session = re.fullmatch(r'AT\+CGACT=([01]),1', command)
    if session:
        if searching:
            return '+CME ERROR: 30'
        state['data'] = session[1] == '1'
        return ''
    if command == 'AT+COPS?':
        if searching:
            return '+COPS: %d' % bool(state['plmn'])
        return '+COPS: 1,2,"%s",%d' % (state['plmn'], state['act']) if state['plmn'] else '+COPS: 0,0,"%s",7' % ('CHINA MOBILE' if first else 'CHN-UNICOM')
    return {'AT+CEREG?': '+CEREG: 0,%d' % (2 if searching else 1), 'AT+CREG?': '+CREG: 2,%d' % (2 if searching else 1),
            'AT+QCFG="nwscanmode"': '+QCFG: "nwscanmode",%d' % state['scan'], 'AT+QCFG="roamservice"': '+QCFG: "roamservice",%d' % state['roam'],
            'AT+CGACT?': '+CGACT: 1,%d\r\n+CGACT: 5,%d' % (state['data'], not searching),
            'AT': '', 'ATI': 'Quectel\r\nEC20F\r\nRevision: EC20CEFAGR08A03M4G', 'AT+CSQ': '+CSQ: 99,99' if searching else '+CSQ: 25,99'}.get(command)


def fake_exchange(command, timeout=3.0, device=None):
    """The spare AT port: canned answers captured from a real EC20 (identifiers replaced)."""
    name = scenario()
    if name == 'offline':
        raise OSError('spare AT port not present')
    first = device in (None, 'quectel0')
    answer = fake_network(command, device, name == 'unregistered' and first)
    if answer is None:
        answer = (AT_SEARCHING if name == 'unregistered' and first else AT_HEALTHY if first else AT_SECOND).get(command)
    if answer is None or answer.startswith('+CME'):
        return '\r\n' + (answer or 'ERROR') + '\r\n'
    # QTEMP really answers without the blank line before OK; that is what trips chan_quectel.
    return '\r\n' + answer + ('\r\nOK\r\n' if command == 'AT+QTEMP' else '\r\n\r\nOK\r\n')


def seed_calls(now):
    """CDR rows shaped like the ones Asterisk 20 writes through cdr_sqlite3_custom (see deploy/selftest.sh)."""
    calls.CDR_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(calls.CDR_DB)
    c.execute('CREATE TABLE IF NOT EXISTS cdr (AcctId INTEGER PRIMARY KEY, ' + ', '.join(calls.CDR_COLUMNS) + ')')
    c.execute('DELETE FROM cdr')
    seq = [0]

    def leg(link, start, channel, dstchannel, src, dst, lastapp, lastdata, duration, billsec, disposition, context='incoming-mobile', userfield=''):
        seq[0] += 1
        answered = start + duration - billsec if disposition == 'ANSWERED' else 0
        c.execute('INSERT INTO cdr(' + ', '.join(calls.CDR_COLUMNS) + ') VALUES(' + ','.join('?' * len(calls.CDR_COLUMNS)) + ')',
                  ('%.6f' % start, '%.6f' % answered, '%.6f' % (start + duration), '"" <%s>' % src, src, dst, context, channel, dstchannel,
                   lastapp, lastdata, str(duration), str(billsec), disposition, '%d.%d' % (start, seq[0]), link, userfield))

    ring = 'PJSIP/1001&PJSIP/1002&PJSIP/1003&PJSIP/1465,45'
    def incoming(n, ago, number, answered_by=None, talk=0, rang=12, blocked=False, nobody=False):
        start, link, chan = now - ago, '%d.%d' % (now - ago, n), 'Quectel/quectel0-01%08x' % n
        if blocked:
            leg(link, start, chan, '', number, 'blocked', 'Hangup', '21', 0, 0, 'NO ANSWER', userfield='blocked')
        elif nobody:
            leg(link, start, chan, '', number, 's', 'Dial', ring, 0, 0, 'NO ANSWER')
        else:
            for ext in ('1001', '1002'):
                hit = ext == answered_by
                leg(link, start, chan, 'PJSIP/%s-%08x' % (ext, n), number, 's', 'Dial', ring, rang + (talk if hit else 0), talk if hit else 0, 'ANSWERED' if hit else 'NO ANSWER')

    def outgoing(n, ago, ext, number, talk=0, rang=8, disposition='ANSWERED', connected=True):
        start, link = now - ago, '%d.%d' % (now - ago, n)
        leg(link, start, 'PJSIP/%s-%08x' % (ext, n), 'Quectel/quectel0-01%08x' % n if connected else '', ext, number, 'Dial',
            'Quectel/quectel0/%s,60' % number, rang + talk, talk, disposition, context='from-lan')

    # oldest first: Asterisk numbers CDR rows in the order calls end
    incoming(1, 9 * 86400, '13612345678', answered_by='1001', talk=36, rang=14)
    outgoing(2, 6 * 86400, '1465', '13800138000', rang=0, disposition='NO ANSWER', connected=False)
    outgoing(3, 5 * 86400, '1001', '4008001234', talk=421, rang=11)
    incoming(4, 4 * 86400, '', rang=18)
    outgoing(5, 3 * 86400, '1002', '13700001111', rang=4, disposition='BUSY')
    incoming(6, 2 * 86400 + 7200, '13901234567', answered_by='1002', talk=754, rang=6)
    outgoing(7, 2 * 86400, '1001', '13901234567', rang=22, disposition='NO ANSWER')
    incoming(8, 30 * 3600, '95588', blocked=True)
    incoming(9, 26 * 3600, '02161234567', nobody=True)
    outgoing(10, 5 * 3600, '1002', '10086', talk=62)
    incoming(11, 3 * 3600, '+8613800138000', rang=31)
    incoming(12, 40 * 60, '13901234567', answered_by='1001', talk=185, rang=9)
    # a leg that never touched the modem (SMS hand-off channel): the housekeeping removes these
    leg('%d.99' % (now - 600), now - 600, 'Local/sms@incoming-mobile-00000001;2', '', '10086', 'sms', 'AGI', '/opt/ec20-panel/sms.py,agi', 0, 0, 'ANSWERED')
    c.commit()
    c.close()
    return seq[0]


def seed_metrics(now):
    """Three days of plausible signal samples, with one short outage yesterday."""
    metrics.init()
    import math
    with metrics.connect() as c:
        c.execute('DELETE FROM samples')
        start = int(now) - 3 * 86400
        start -= start % 60
        rows = []
        for i in range(3 * 1440):
            t = start + i * 60
            wave = math.sin(i / 97.0) * 5 + math.sin(i / 13.0) * 2
            down = 1440 + 600 <= i < 1440 + 613
            rows.append((t, None if down else round(-63 + wave), None if down else round(-97 + wave * 1.4),
                         None if down else round(-11 + wave / 3), None if down else round(9 + wave), 0 if down else 1))
        c.executemany('INSERT OR REPLACE INTO samples(ts,dbm,rsrp,rsrq,sinr,registered) VALUES(?,?,?,?,?,?)', rows)


def seed_esim():
    state = {'euicc': True, 'eid': '89049032000001000000001234567890', 'seq': 217, 'next': 3, 'profiles': [
        {'iccid': '89860012345678901232', 'isdpAid': 'A0000005591010FFFFFFFF8900001000', 'profileState': 'enabled', 'profileNickname': '主号',
         'serviceProviderName': 'China Mobile', 'profileName': 'CMCC eSIM', 'iconType': 'none', 'icon': None, 'profileClass': 'operational', 'smdp': 'rsp.example.com'},
        {'iccid': '89852000001234567890', 'isdpAid': 'A0000005591010FFFFFFFF8900001100', 'profileState': 'disabled', 'profileNickname': None,
         'serviceProviderName': 'Demo Roaming', 'profileName': 'Travel Data 5GB', 'iconType': 'none', 'icon': None, 'profileClass': 'operational', 'smdp': 'smdp.example.net'},
        {'iccid': '89012600001234567895', 'isdpAid': 'A0000005591010FFFFFFFF8900001200', 'profileState': 'disabled', 'profileNickname': '备用',
         'serviceProviderName': 'Example Wireless', 'profileName': 'Prepaid', 'iconType': 'none', 'icon': None, 'profileClass': 'operational', 'smdp': 'rsp.example.org'},
    ], 'notifications': [
        {'seqNumber': 215, 'profileManagementOperation': 'install', 'notificationAddress': 'smdp.example.net', 'iccid': '89852000001234567890'},
        {'seqNumber': 217, 'profileManagementOperation': 'enable', 'notificationAddress': 'rsp.example.com', 'iccid': '89860012345678901232'},
    ]}
    (DB / 'fake-euicc.json').write_text(json.dumps(state, ensure_ascii=False))


def fake_post_bark(url, title, body, **extra):
    """No network: every push is appended to data/bark-pushes.jsonl so tests can see what would be sent."""
    if 'fail' in url:
        raise RuntimeError('Bark 推送失败（开发模拟）')
    with (DB / 'bark-pushes.jsonl').open('a') as out:
        out.write(json.dumps({'title': title, 'body': body, **extra}, ensure_ascii=False) + '\n')
    return True


def bark_target_id(url):
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def seed_sms(now):
    bark_sent = 'Bark 已推送 1/1 个地址'
    bark_partial = 'Bark 已推送 1/2 个地址，1 个推送失败；短信已保存在收件箱'
    bark_failed = 'Bark 已推送 0/1 个地址，1 个推送失败；短信已保存在收件箱'
    bark_pending = 'Bark 已推送 0/1 个地址，1 个等待重试；短信已保存在收件箱'
    bark_disabled = '未启用 Bark 推送；短信已保存在收件箱'
    # (direction, number, body, days_ago, hour, status, detail, bark_status, source_ts)
    rows = [
        # 运营商服务通知（10086），含一条长短信
        ('in', '10086', '【中国移动】您本月套餐流量已使用80%，回复CXLL至10086可关闭本短信。', 1, 9, 'received', bark_sent, 'sent', 'ts10001'),
        ('in', '10086', '【中国移动】尊敬的用户，您的手机号码138****8000于11月20日办理的来电显示套餐已生效，今后呼出电话时将为被叫方显示您的号码。如需退订本服务，请回复"TD"至10086；如需再次开通，请回复"KT"至10086。详询10086。', 1, 10, 'received', bark_partial, 'partial', 'ts10002'),
        ('in', '10086', '【中国移动】您有一条彩信待接收，请回复CM回到10086接收。', 3, 8, 'received', bark_failed, 'failed', 'ts10003'),
        ('out', '10086', 'CXLL', 2, 15, 'delivered', '已收到送达报告', '', ''),
        ('in', '10086', '【中国移动】尊敬的用户，您本月账单已出，回复ZD至10086查询详单。', 8, 9, 'received', bark_pending, 'pending', 'ts10004'),
        ('out', '10086', 'ZD', 6, 11, 'queued', '已加入发送队列；暂未收到模组确认', '', ''),
        # 银行验证码（95588）
        ('in', '95588', '【示例银行】验证码 483920，您正在进行转账操作，验证码10分钟内有效。请勿泄露给他人。', 1, 14, 'received', bark_sent, 'sent', 'ts10005'),
        ('in', '95588', '【示例银行】验证码 726153，您正在登录手机银行，验证码5分钟内有效。', 2, 10, 'received', bark_partial, 'partial', 'ts10006'),
        ('in', '95588', '【示例银行】验证码 905471，您正在绑定新设备，请完成验证。', 4, 16, 'received', bark_failed, 'failed', 'ts10007'),
        ('in', '95588', '【示例银行】验证码 318764，异地登录提醒，请确认是否本人操作。', 6, 9, 'received', bark_disabled, 'disabled', 'ts10008'),
        ('in', '95588', '【示例银行】验证码 552098，您尾号6688的账户发生大额支出，请及时核实。', 9, 20, 'received', bark_sent, 'sent', 'ts10009'),
        ('in', '95588', '【示例银行】验证码 847362，您正在修改支付密码，请谨慎操作。', 12, 11, 'received', bark_pending, 'pending', 'ts10010'),
        # 其他服务通知（106900001234）
        ('in', '106900001234', '【便民服务】您预约的11月25日体检已确认，请携带身份证按时到店。', 2, 9, 'received', bark_sent, 'sent', 'ts10011'),
        ('in', '106900001234', '【便民服务】您的快递已放入小区智能柜，取件码 6-2-8041，48小时内有效。', 5, 15, 'received', bark_failed, 'failed', 'ts10012'),
        ('in', '106900001234', '【便民服务】本月水费账单已生成，金额 86.50 元，可在公众号查询。', 11, 10, 'received', bark_sent, 'sent', 'ts10013'),
        ('in', '106900001234', '【便民服务】您有一条新的政务通知待查收，请登录平台查看。', 17, 14, 'received', bark_partial, 'partial', 'ts10014'),
        # 私人会话：入站 +86 形式，出站裸号形式（canon 合并为一个会话）
        ('in', '+8613901234567', '晚上一起吃饭吗？', 1, 20, 'received', bark_sent, 'sent', 'ts10015'),
        ('out', '13901234567', '好啊，老地方七点', 1, 20, 'delivered', '已收到送达报告', '', ''),
        ('in', '+8613901234567', '我先到，你慢慢来', 2, 8, 'received', bark_pending, 'pending', 'ts10016'),
        ('out', '13901234567', '好的，到了给你打电话', 2, 8, 'submitted', '运营商已接受，等待送达报告', '', ''),
        ('in', '+8613901234567', '昨天那家店不错，下次再去', 4, 19, 'received', bark_failed, 'failed', 'ts10017'),
        ('out', '13901234567', '周末去爬山？', 5, 9, 'failed', '模块发送失败', '', ''),
        ('in', '+8613901234567', '好呀', 7, 12, 'received', bark_sent, 'sent', 'ts10018'),
        ('out', '13901234567', '那就这么定了', 9, 10, 'unknown', '提交结果未知，请核对接收端，避免重复发送', '', ''),
        ('in', '+8613901234567', '记得带伞，天气预报有雨', 13, 18, 'received', bark_sent, 'sent', 'ts10019'),
        # 运营商号查询（10010）
        ('in', '10010', '【示例运营商】您本月国内通话 xxx 分钟，详询10010。', 3, 9, 'received', bark_sent, 'sent', 'ts10020'),
        ('in', '10010', '【示例运营商】您有一条流量提醒：本月高频流量已用60%。', 6, 14, 'received', bark_partial, 'partial', 'ts10021'),
        ('in', '10010', '【示例运营商】套餐外流量使用提醒，超出部分按标准资费计费。', 10, 11, 'received', bark_failed, 'failed', 'ts10022'),
        ('in', '10010', '【示例运营商】您本月积分已到账，可在营业厅兑换权益。', 14, 16, 'received', bark_sent, 'sent', 'ts10023'),
        # 银联服务（10658123456）
        ('in', '10658123456', '【银联服务】您尾号3307的卡11月18日消费 128.00 元，如非本人请回复。', 1, 12, 'received', bark_sent, 'sent', 'ts10024'),
        ('in', '10658123456', '【银联服务】您的信用卡还款日为每月20日，请保持余额充足。', 4, 10, 'received', bark_disabled, 'disabled', 'ts10025'),
        ('in', '10658123456', '【银联服务】您尾号5521的卡分期账单已出，本期应还 860.00 元。', 8, 15, 'received', bark_pending, 'pending', 'ts10026'),
        ('in', '10658123456', '【银联服务】境外用卡安全提醒：近期境外盗刷高发，请设置交易限额。', 13, 9, 'received', bark_failed, 'failed', 'ts10027'),
        ('in', '10658123456', '【银联服务】您尾号8842的卡11月积分已入账，可兑换里程。', 18, 17, 'received', bark_sent, 'sent', 'ts10028'),
        # 铁路订票（12306，虚构内容）
        ('in', '12306', '【订票服务】您预订的 G1234 次列车 11月22日 08:30 开往上海的车票已出票，请及时取票。', 2, 8, 'received', bark_sent, 'sent', 'ts10029'),
        ('in', '12306', '【订票服务】您有一笔未支付的订单将于24小时后自动取消，请尽快支付。', 7, 18, 'received', bark_partial, 'partial', 'ts10030'),
        ('in', '12306', '【订票服务】G5678 次列车 12月1日车票已放票，余票紧张，请尽快购买。', 12, 9, 'received', bark_failed, 'failed', 'ts10031'),
        ('in', '12306', '【订票服务】您的常用联系人已通过实名认证，乘车时可直接使用。', 19, 14, 'received', bark_sent, 'sent', 'ts10032'),
        # 保险服务（95533）
        ('in', '95533', '【示例保险】您投保的车险保单已续保，保费 2450 元，可在APP查看。', 5, 10, 'received', bark_sent, 'sent', 'ts10033'),
        ('in', '95533', '【示例保险】您名下车辆交强险将于30天后到期，请及时续保。', 9, 15, 'received', bark_pending, 'pending', 'ts10034'),
        ('in', '95533', '【示例保险】您的健康险体检报告已生成，请登录查看。', 15, 11, 'received', bark_failed, 'failed', 'ts10035'),
        ('in', '95533', '【示例保险】冬季意外险特惠活动开启，保费低至 9.9 元/月。', 20, 13, 'received', bark_sent, 'sent', 'ts10036'),
    ]
    with sms.connect() as c:
        c.execute("DELETE FROM messages WHERE id GLOB 'devsms*'")
        c.executemany(
            'INSERT INTO messages(id,direction,number,body,created,status,detail,source_ts,bark_status)'
            ' VALUES(?,?,?,?,?,?,?,?,?)',
            [(f'devsms{i:04d}', direction, number, body,
              now - days * 86400 - hour * 3600, status, detail, source_ts, bark)
             for i, (direction, number, body, days, hour, status, detail, bark, source_ts)
             in enumerate(rows, 1)])
    return len(rows)


def seed_incidents(now):
    good = {'state': 'Free', 'registration': 'Registered, home network', 'signal': '25, -63 dBm',
            'provider': 'CHINA MOBILE', 'voice': True, 'sms': True, 'active_channels': 0,
            'modem_calls': 0, 'tasks': 0, 'commands': 0, 'usb_audio': True, 'usb_control': True}
    bad = {'state': 'GSM not registered', 'registration': 'Not registered, but searching',
           'signal': '9, -95 dBm', 'provider': '', 'voice': True, 'sms': True, 'active_channels': 0,
           'modem_calls': 0, 'tasks': 0, 'commands': 0, 'usb_audio': True, 'usb_control': True}
    # 9 天前：一次异常后 1 分钟恢复（短暂异常）
    t = now - 9 * 86400
    eventlog.observe('unhealthy', 1, bad, t)
    eventlog.observe('healthy', 0, good, t + 60)
    # 5 天前：连续三次异常确认，通道重连 + 冷却 + 模块重启，13 分钟后恢复
    t = now - 5 * 86400
    eventlog.observe('unhealthy', 1, bad, t)
    eventlog.observe('unhealthy', 2, bad, t + 60)
    eventlog.observe('unhealthy', 3, bad, t + 120)
    eventlog.action('channel', '正在重新连接电话短信通道…', now=t + 180)
    eventlog.action('cooldown', '恢复操作冷却中，请稍后重试', result='waiting', now=t + 240)
    eventlog.action('modem', '正在重启模块并等待重新驻网…', now=t + 300)
    eventlog.observe('healthy', 0, good, t + 13 * 60)
    # 2 天前：面板手动重启模块
    t = now - 2 * 86400
    ident = eventlog.action('manual', '用户从面板请求重启 EC20 模块',
                            source='manual', p=good, now=t)
    eventlog.action('modem', '正在软重启 EC20 模块并等待重新驻网…',
                    source='manual', ident=ident, now=t + 30)
    eventlog.action('recovered', '检测确认电话短信通道恢复就绪；实际业务仍需测试',
                    result='verified', source='manual', ident=ident, now=t + 60)
    return t


def seed_watchdog(now, last_manual):
    recoveries = [
        (now - 5 * 86400 + 180, 'channel'),
        (now - 5 * 86400 + 300, 'modem'),
        (last_manual, 'manual'),
    ]
    (DB / 'watchdog-recoveries').write_text(''.join(f'{int(t)} {a}\n' for t, a in recoveries))
    tid1, tid2 = bark_target_id(BARK_IPHONE), bark_target_id(BARK_IPAD)
    events = [
        {'id': '900001-outage', 'created': now - 4 * 86400, 'title': 'EC20 异常提醒',
         'body': '电话短信通道连续异常，自动巡检已记录，请关注。',
         'targets': {tid1: {'state': 'sent'}, tid2: {'state': 'pending'}}},
        {'id': '900001-recovered', 'created': now - 4 * 86400 + 900, 'title': 'EC20 已恢复',
         'body': '电话短信通道已恢复就绪，蜂窝上网保持关闭。',
         'targets': {tid1: {'state': 'sent'}, tid2: {'state': 'sent'}}},
        {'id': '900002-outage', 'created': now - 86400, 'title': 'EC20 异常提醒',
         'body': '模块未注册语音网络，巡检持续观察中。',
         'targets': {tid1: {'state': 'failed'}, tid2: {'state': 'pending'}}},
    ]
    (DB / 'watchdog-notifications.json').write_text(json.dumps(events, ensure_ascii=False))
    diagnostics.write_json(DB / 'panel-repair.json',
                           {'state': 'idle', 'message': '尚未执行手动修复', 'updated_at': now})


def host_health():
    now = time.time()
    return {'checked_at': now, 'wwan_present': 1, 'wwan_up': 0, 'firewall_blocked': 1,
            'cron_enabled': 1, 'enabled': 1, 'watchdog_checked_at': now,
            'watchdog_state': 'healthy', 'modems': {d: {'state': 'healthy', 'checked_at': now} for d in modems.ids()}}


def host_health_loop():
    while True:
        try:
            diagnostics.write_json(DB / 'watchdog-host-health.json', host_health())
        except Exception:
            pass
        time.sleep(20)


def seed():
    now = time.time()
    ETC.mkdir(parents=True, exist_ok=True)
    DB.mkdir(parents=True, exist_ok=True)
    items = [
        {'number': '1001', 'name': '客厅话机', 'password': 'dev1001' + 'x' * 17},
        {'number': '1002', 'name': '手机 Linphone', 'password': 'dev1002' + 'x' * 17},
        {'number': '1003', 'name': '书房', 'password': 'dev1003' + 'x' * 17},
        {'number': '1465', 'name': '测试分机', 'password': 'dev1465' + 'x' * 17},
    ]
    base = ('[transport-udp]\ntype=transport\nprotocol=udp\nbind=0.0.0.0:5060\nallow_reload=yes\n'
            '[transport-udp6]\ntype=transport\nprotocol=udp\nbind=[::]:5060\nallow_reload=yes\n')
    # two EC20 on the router's USB ports: the first becomes quectel0, the second waits to be added in the panel
    fakeusb.plug(DEV / 'hw', '1-4')
    fakeusb.plug(DEV / 'hw', '1-5')
    modems.sync()
    server.sync_quectel()
    (DB / 'panel-pjsip-base.conf').write_text(base)
    (DB / 'panel-extensions.json').write_text(json.dumps(items, ensure_ascii=False))
    (ETC / 'pjsip.conf').write_text(server.render(items))
    (ETC / 'modules.conf').write_text('[modules]\nautoload=no\n')
    server.ensure_asterisk_config()
    server.sync_incoming(items, reload=False)
    (DB / 'panel-auth.json').write_text(json.dumps(
        {'username': PANEL_USER, 'password': PANEL_PASSWORD}, ensure_ascii=False))
    (DB / 'panel-sms-config.json').write_text(json.dumps({
        'ami_user': 'dev', 'ami_secret': 'dev',
        'bark_targets': [
            {'id': bark_target_id(BARK_IPHONE), 'name': 'iPhone', 'url': BARK_IPHONE, 'enabled': True},
            {'id': bark_target_id(BARK_IPAD), 'name': 'iPad', 'url': BARK_IPAD, 'enabled': False},
        ]}, ensure_ascii=False))
    sms.init()
    count = seed_sms(now)
    with eventlog.connect() as c:
        has_incidents = c.execute('SELECT count(*) FROM incidents').fetchone()[0] > 0
    last_manual = now - 2 * 86400
    if not has_incidents:
        last_manual = seed_incidents(now)
    seed_watchdog(now, last_manual)
    diagnostics.write_json(DB / 'watchdog-host-health.json', host_health())
    legs = seed_calls(now)
    seed_metrics(now)
    seed_esim()
    (DB / 'astdb.json').write_text(json.dumps({'/ec20-blacklist/' + n: str(int(now - 30 * 3600)) for n in calls.variants('95588')[1]}))
    (DEV / 'seeded').write_text('ok\n')
    print('seeded %d SMS, %d call legs, signal history, eSIM simulator, 3 incident groups, bark targets, watchdog state' % (count, legs), flush=True)


def main():
    parser = argparse.ArgumentParser(description='EC20 panel dev server (fake hardware)')
    parser.add_argument('--port', type=int, default=18081)
    parser.add_argument('--reset', action='store_true', help='wipe .devdata and re-seed')
    parser.add_argument('--secure-cookies', action='store_true', help='production cookie mode (__Host- prefix, Secure); needs HTTPS in front')
    args = parser.parse_args()
    panelapi.DEV = not args.secure_cookies

    server.ROOT = ETC
    server.DATA = DB
    sms.DATA = DB
    sms.DB = DB / 'panel-sms.sqlite3'
    sms.CFG = DB / 'panel-sms-config.json'
    diagnostics.DATA = DB
    eventlog.DATA = DB
    calls.DATA = DB
    calls.CDR_DB = DEV / 'log' / 'master.db'
    metrics.DATA = DB
    modems.DATA = DB
    modem.exchange = fake_exchange
    modem.available = lambda device=None: scenario() != 'offline'
    # the first modem holds an eSIM card (fake-euicc.json), every other one an ordinary SIM
    esim.LPAC = [sys.executable, str(FIXTURES / 'fake_lpac.py'), '--state', str(DB / 'fake-euicc{suffix}.json')]
    server.AUTH = {'username': PANEL_USER, 'password': PANEL_PASSWORD}
    panelapi.SIP.update({'public_host': 'gw.example.com', 'lan_host': '192.168.1.1'})

    if args.reset:
        shutil.rmtree(DEV, ignore_errors=True)
    fakeusb.use(modems, DEV / 'hw')
    if not (DEV / 'seeded').exists():
        seed()
    modems.sync()

    fake = FakeCLI()
    modem.reboot = lambda device: fake.repair(device, reboot=True)
    server.cli = fake
    diagnostics.configure(fake, sms)
    calls.configure(fake, sms)
    panelapi.configure(cli=fake, load=server.load, persist=server.persist, lock=server.LOCK,
                       auth=server.AUTH, change_password=server.change_panel_password,
                       sms=sms, diagnostics=diagnostics, eventlog=eventlog,
                       modem=modem, calls=calls, metrics=metrics, esim=esim, modems=modems, apply_modems=server.apply_modems)
    sms.AMI_UP = True
    sms.AMI = FakeAMI
    sms._post_bark = fake_post_bark

    threading.Thread(target=host_health_loop, daemon=True).start()
    metrics.start(server.signal_samples)

    def call_poll():
        while True:
            try:
                calls.process_new()
            except Exception:
                pass
            time.sleep(5)
    threading.Thread(target=call_poll, daemon=True).start()

    httpd = ThreadingHTTPServer(('127.0.0.1', args.port), panelapi.Handler)
    print('EC20 panel dev server: http://127.0.0.1:%d/' % args.port, flush=True)
    print('login: %s / %s' % (PANEL_USER, PANEL_PASSWORD), flush=True)
    print('scenario: %s (edit %s: healthy|call|unregistered|offline)' % (scenario(), SCENARIO_PATH), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == '__main__':
    main()
