"""Tests for several modems: USB discovery and device nodes, generated Asterisk configuration,
per-modem SMS / calls / signal / repair, and the HTTP endpoints.

Run: python3 backend/tests/test_modems.py
"""
import json
import os
import pathlib
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

BACKEND = pathlib.Path(__file__).resolve().parent.parent
for extra in ('', 'tests', 'fixtures'):
    sys.path.insert(0, str(BACKEND / extra))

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
BASE = pathlib.Path(TMP.name)


COUNT = [0]


def fresh(name):
    """A new scratch root with an empty USB tree; every module points at it."""
    COUNT[0] += 1
    root = BASE / ('%s-%d' % (name, COUNT[0]))
    fakeusb.use(modems, root)
    data, etc = root / 'data', root / 'etc'
    etc.mkdir(exist_ok=True)
    modems.DATA = server.DATA = sms.DATA = diagnostics.DATA = eventlog.DATA = calls.DATA = metrics.DATA = data
    server.ROOT = etc
    sms.DB, sms.CFG = data / 'panel-sms.sqlite3', data / 'panel-sms-config.json'
    sms.CFG.write_text(json.dumps({'ami_user': 'x', 'ami_secret': 'y', 'bark_targets': []}))
    return root


def nodes():
    return {p.name: p.read_text() for p in sorted(modems.NODES.iterdir())} if modems.NODES.exists() else {}


class Cli(FakeCLI):
    """Device state per modem; records commands; `busy` makes Asterisk report a channel."""

    def __init__(self):
        super().__init__()
        self.busy = False
        self.states = {}
        self.channels = []

    def __call__(self, command):
        if command.startswith('quectel show device state '):
            self.commands.append(command)
            name = command.rsplit(' ', 1)[1]
            return fixture('device-state.txt').replace('quectel0', name).replace('State                   : Free', 'State                   : ' + self.states.get(name, 'Free'))
        if command == 'core show channels count':
            count = len(self.channels) or int(self.busy)
            return '%d active channel%s\n' % (count, '' if count == 1 else 's')
        if command == 'core show channels concise':
            return '\n'.join(self.channels)
        return super().__call__(command)


class DiscoveryTests(unittest.TestCase):
    def test_first_modem_binds_itself_and_gets_nodes(self):
        root = fresh('d1')
        items, found, _ = modems.sync()
        self.assertEqual((items[0]['id'], items[0]['usb'], found, nodes()), ('quectel0', None, {}, {}))
        self.assertIn('还没有检测到', modems.view()['modems'][0]['problem'])
        fakeusb.plug(root, '1-4')
        items, found, changed = modems.sync()
        self.assertTrue(changed)
        self.assertEqual({k: items[0][k] for k in ('usb', 'data', 'audio', 'side')}, {'usb': '1-4', 'data': 2, 'audio': 1, 'side': 3})
        self.assertEqual(nodes(), {'quectel0-audio': '188:1', 'quectel0-data': '188:2', 'quectel0-side': '188:3'})
        self.assertEqual((root / 'data/panel-modems.list').read_text(), 'quectel0 1-4 2 1 模组 1\n')
        v = modems.view()
        self.assertEqual((v['modems'][0]['present'], v['modems'][0]['model'], v['modems'][0]['default'], v['detected']), (True, 'Quectel EC20 / EC25', True, []))
        self.assertEqual(modems.side_port('quectel0'), str(modems.NODES / 'quectel0-side'))
        self.assertEqual(modems.sync()[2], False)                     # nothing to do the second time

    def test_renumbering_and_unplugging(self):
        root = fresh('d2')
        fakeusb.plug(root, '1-4')
        modems.sync()
        # the modem resets and comes back with other ttyUSB numbers
        fakeusb.unplug(root, '1-4')
        modems.sync()
        self.assertEqual(nodes(), {})                                 # no stale node that could point at another device
        self.assertIn('没有检测到模组', modems.view()['modems'][0]['problem'])
        fakeusb.plug(root, '1-4', first=4)
        modems.sync()
        self.assertEqual(nodes(), {'quectel0-audio': '188:5', 'quectel0-data': '188:6', 'quectel0-side': '188:7'})

    def test_single_modem_follows_to_another_port_but_several_do_not(self):
        root = fresh('d3')
        fakeusb.plug(root, '1-4')
        modems.sync()
        fakeusb.unplug(root, '1-4')
        fakeusb.plug(root, '1-2')
        items, _, _ = modems.sync()
        self.assertEqual((items[0]['usb'], nodes()['quectel0-data']), ('1-2', '188:2'))
        fakeusb.plug(root, '1-3')
        added = modems.add({'usb': '1-3', 'name': '副卡'})
        self.assertEqual((added['id'], added['data'], added['audio'], added['side']), ('quectel1', 2, 1, 3))
        self.assertEqual(nodes()['quectel1-data'], '188:6')
        # with two modems a moved one is not rebound by guessing
        fakeusb.unplug(root, '1-3')
        fakeusb.plug(root, '1-5')
        items, _, _ = modems.sync()
        self.assertEqual([m['usb'] for m in items], ['1-2', '1-3'])
        v = modems.view()
        self.assertEqual(([d['usb'] for d in v['detected']], v['modems'][1]['present'], 'quectel1-data' in nodes()), (['1-5'], False, False))
        moved, restart = modems.update({'id': 'quectel1', 'usb': '1-5'})
        self.assertEqual((moved['usb'], restart, nodes()['quectel1-data']), ('1-5', True, '188:6'))

    def test_other_usb_serial_devices(self):
        root = fresh('d4')
        fakeusb.plug(root, '1-1', fakeusb.ADAPTER)        # a console adapter: never offered, never touched
        fakeusb.plug(root, '1-2', fakeusb.UNKNOWN)        # an unknown modem: offered, ports must be chosen
        fakeusb.plug(root, '1-3', fakeusb.SIM7600)
        items, found, _ = modems.sync()
        self.assertEqual(sorted(found), ['1-2', '1-3'])
        self.assertEqual((items[0]['usb'], items[0]['audio'], items[0]['side']), ('1-3', 4, None))   # the known model is bound, not the unknown one
        self.assertEqual(sorted(nodes()), ['quectel0-audio', 'quectel0-data'])
        self.assertIsNone(modems.side_port('quectel0'))
        detected = modems.view()['detected']
        self.assertEqual([(d['usb'], d['known'], d['suggestion']) for d in detected], [('1-2', False, {'data': None, 'audio': None, 'side': None})])
        with self.assertRaises(ValueError):
            modems.add({'usb': '1-2'})                    # no ports chosen
        with self.assertRaises(ValueError):
            modems.add({'usb': '1-2', 'data': 2, 'audio': 2})
        with self.assertRaises(ValueError):
            modems.add({'usb': '1-2', 'data': 2, 'audio': 9})
        with self.assertRaises(ValueError):
            modems.add({'usb': '1-1', 'data': 0, 'audio': 0})
        ok = modems.add({'usb': '1-2', 'data': 2, 'audio': 1, 'side': 3, 'name': '备用'})
        self.assertEqual((ok['id'], modems.label(ok), modems.label('quectel0'), modems.label('quectel7')), ('quectel1', '备用', '模组 1', '模组 8'))

    def test_registry_rules(self):
        root = fresh('d5')
        fakeusb.plug(root, '1-4')
        fakeusb.plug(root, '1-5')
        modems.sync()
        with self.assertRaises(ValueError):
            modems.update({'id': 'quectel0', 'enabled': False})       # the only enabled modem
        with self.assertRaises(ValueError):
            modems.remove('quectel0')
        with self.assertRaises(ValueError):
            modems.add({'usb': '1-4'})                                # already configured
        second = modems.add({'usb': '1-5', 'ring': ['1002', '9999']}, ['1001', '1002'], avoid={'quectel1'})
        self.assertEqual((second['id'], second['ring']), ('quectel2', ['1002']))   # quectel1 still has stored messages
        for bad in ({'id': 'quectel2', 'name': 'x' * 21}, {'id': 'quectel2', 'enabled': 'no'}, {'id': 'quectel9'}, {'id': 'quectel2', 'ring': 'all'}, {'id': 'quectel2', 'usb': '1-4'}):
            with self.assertRaises(ValueError):
                modems.update(bad)
        self.assertEqual(modems.update({'id': 'quectel2', 'name': '工作卡', 'ring': None})[1], False)      # no driver reload for a name
        self.assertEqual(modems.update({'id': 'quectel0', 'enabled': False})[1], True)
        self.assertEqual((modems.ids(), modems.default_id(), sorted(nodes())), (['quectel2'], 'quectel2', ['quectel2-audio', 'quectel2-data', 'quectel2-side']))
        self.assertEqual((root / 'data/panel-modems.list').read_text(), 'quectel2 1-5 2 1 工作卡\n')
        self.assertEqual(modems.resolve(None), 'quectel2')
        with self.assertRaises(ValueError):
            modems.remove('quectel2')                     # quectel0 is still configured, but disabled
        self.assertEqual(modems.ids(), ['quectel2'])
        for bad in ('quectel0', 'quectel5', 'x', 5):
            with self.assertRaises(ValueError):
                modems.resolve(bad)
        modems.update({'id': 'quectel0', 'enabled': True})
        self.assertEqual(modems.remove('quectel2')['id'], 'quectel2')
        self.assertEqual((modems.ids(), sorted(nodes())), (['quectel0'], ['quectel0-audio', 'quectel0-data', 'quectel0-side']))
        with self.assertRaises(ValueError):
            modems.add({'usb': '1-5'}, avoid={'quectel%d' % i for i in range(1, 10)})

    def test_broken_registry_does_not_bind_a_different_line(self):
        root = fresh('bad-registry')
        fakeusb.plug(root, '1-4')
        registry = root / 'data/panel-modems.json'
        for bad in ('[', '[]', '[{"id":"quectel1","enabled":0}]', '[{"id":"quectel2"},{"id":"quectel2"}]',
                    '[{"id":"quectel1","usb":"1-4"},{"id":"quectel3","usb":"1-4"}]'):
            registry.write_text(bad)
            with self.assertRaises(ValueError):
                modems.sync()
            self.assertEqual(registry.read_text(), bad)

    def test_without_mknod_falls_back_to_mapped_ports(self):
        # a container started from the compose file of 2.2: no CAP_MKNOD, ttyUSB1-3 mapped by name
        root = fresh('d6')
        fakeusb.plug(root, '1-4')

        def refuse(*_):
            raise PermissionError('mknod')
        saved = modems.MAKE_NODE, modems.IS_DEVICE
        modems.MAKE_NODE, modems.IS_DEVICE = refuse, lambda path: path.exists()
        try:
            modems.sync()
            self.assertEqual(sorted(os.listdir(modems.NODES)) if modems.NODES.exists() else [], [])
            self.assertIn('无法访问它的串口', modems.view()['modems'][0]['problem'])
            for n in (1, 2):
                (root / 'dev' / ('ttyUSB%d' % n)).write_text('')
            modems.sync()
            self.assertEqual({n: os.readlink(modems.NODES / n) for n in sorted(os.listdir(modems.NODES))},
                             {'quectel0-audio': str(root / 'dev/ttyUSB1'), 'quectel0-data': str(root / 'dev/ttyUSB2')})
            v = modems.view()['modems'][0]
            self.assertEqual((v['present'], v['ports']['side'], v['problem'], modems.side_port('quectel0')), (True, False, None, None))
            modems.sync()                                 # stable: links are not rewritten
            self.assertEqual(len(os.listdir(modems.NODES)), 2)
        finally:
            modems.MAKE_NODE, modems.IS_DEVICE = saved


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = fresh('config')
        fakeusb.plug(self.root, '1-4')
        fakeusb.plug(self.root, '1-5')
        modems.sync()
        (server.ROOT / 'modules.conf').write_text('[modules]\nautoload=no\nload=func_db.so\n')
        (server.DATA / 'panel-pjsip-base.conf').write_text('[transport-udp]\ntype=transport\n')
        self.items = [{'number': '1001', 'name': 'a', 'password': 'p' * 12}, {'number': '1002', 'name': 'b', 'password': 'q' * 12},
                      {'number': '1003', 'name': 'c', 'password': 'r' * 12}]

    def test_quectel(self):
        self.assertEqual(server.quectel_conf(), server.QUECTEL_HEADER + '[quectel0]\ndata=' + str(modems.NODES) + '/quectel0-data\naudio=' + str(modems.NODES) + '/quectel0-audio\nexten=s\n')
        modems.add({'usb': '1-5'})
        # an existing general part is kept as the owner left it; the device sections are replaced
        (server.ROOT / 'quectel.conf').write_text('[general]\ninterval=15\n[defaults]\ncontext=incoming-mobile\nrxgain=3\n\n[quectel0]\ndata=/dev/ttyUSB2\naudio=/dev/ttyUSB1\nexten=s\n')
        seen = []
        saved, server.cli = server.cli, seen.append
        try:
            self.assertTrue(server.sync_quectel(reload=True))
            text = (server.ROOT / 'quectel.conf').read_text()
            self.assertTrue(text.startswith('[general]\ninterval=15\n[defaults]\ncontext=incoming-mobile\nrxgain=3\n\n[quectel0]\ndata=' + str(modems.NODES) + '/quectel0-data\n'))
            self.assertTrue(text.endswith('[quectel1]\ndata=' + str(modems.NODES) + '/quectel1-data\naudio=' + str(modems.NODES) + '/quectel1-audio\nexten=s\n'))
            self.assertNotIn('ttyUSB', text)
            self.assertEqual(seen, ['quectel reload gracefully'])
            self.assertFalse(server.sync_quectel(reload=True))        # unchanged: the driver is left alone
            self.assertEqual(seen, ['quectel reload gracefully'])
        finally:
            server.cli = saved

    def test_dialplan_one_modem_is_what_it_always_was(self):
        server.sync_incoming(self.items)
        self.assertEqual((server.ROOT / 'extensions.conf').read_text(),
            '[general]\nstatic=yes\nwriteprotect=yes\n[from-lan]\nexten => 600,1,Answer()\n same => n,Echo()\n same => n,Hangup()\n'
            'exten => 1001,1,Dial(PJSIP/1001,30)\n same => n,Hangup()\nexten => 1002,1,Dial(PJSIP/1002,30)\n same => n,Hangup()\nexten => 1003,1,Dial(PJSIP/1003,30)\n same => n,Hangup()\n'
            'exten => _X.,1,Dial(Quectel/quectel0/${EXTEN},60)\n same => n,Hangup()\nexten => _+X.,1,Dial(Quectel/quectel0/${EXTEN},60)\n same => n,Hangup()\n'
            '[incoming-mobile]\nexten => s,1,GotoIf($[${DB_EXISTS(ec20-blacklist/${CALLERID(num)})}]?blocked,1)\n same => n,Dial(PJSIP/1001&PJSIP/1002&PJSIP/1003,45)\n same => n,Hangup()\n'
            'exten => blocked,1,Set(CDR(userfield)=blocked)\n same => n,Hangup(21)\n'
            'exten => sms,1,AGI(/opt/ec20-panel/sms.py,agi)\n same => n,Hangup()\nexten => report,1,Hangup()\nexten => ussd,1,Hangup()\n')
        self.assertNotIn('context=', server.render(self.items).split('[1001]', 1)[1])

    def test_lines_follow_the_modem_list_at_startup(self):
        modems.add({'usb': '1-5'})
        self.items[1]['line'] = 'quectel1'
        (server.DATA / 'panel-extensions.json').write_text(json.dumps(self.items))
        (server.ROOT / 'pjsip.conf').write_text(server.render(self.items))
        self.assertFalse(server.sync_lines())                         # in step: the file is left alone
        modems.update({'id': 'quectel1', 'enabled': False})           # e.g. disabled, then the container restarted
        self.assertTrue(server.sync_lines())
        self.assertNotIn('context=', (server.ROOT / 'pjsip.conf').read_text())

    def test_dialplan_two_modems(self):
        modems.add({'usb': '1-5', 'ring': ['1002']}, ['1001', '1002', '1003'])
        self.items[1]['line'] = 'quectel1'
        self.items[2]['line'] = 'quectel7'                            # points at a modem that does not exist: default line
        server.sync_incoming(self.items)
        plan = (server.ROOT / 'extensions.conf').read_text()
        self.assertIn('[from-lan]\nexten => 600,1,Answer()', plan)
        self.assertIn('exten => _X.,1,Dial(Quectel/quectel0/${EXTEN},60)', plan)
        self.assertIn('[from-lan-quectel1]\nexten => 600,1,Answer()\n same => n,Echo()\n same => n,Hangup()\nexten => 1001,1,Dial(PJSIP/1001,30)', plan)
        self.assertIn('exten => _+X.,1,Dial(Quectel/quectel1/${EXTEN},60)\n same => n,Hangup()\n[incoming-mobile]', plan)
        self.assertNotIn('from-lan-quectel7', plan)
        self.assertIn('[incoming-mobile]\nexten => s,1,GotoIf($[${DB_EXISTS(ec20-blacklist/${CALLERID(num)})}]?blocked,1)\n'
                      ' same => n,GotoIf($["${QUECTELNAME}" = "quectel1"]?ring-quectel1,s,1)\n same => n,Dial(PJSIP/1001&PJSIP/1002&PJSIP/1003,45)\n same => n,Hangup()\n', plan)
        self.assertTrue(plan.endswith('exten => ussd,1,Hangup()\n[ring-quectel1]\nexten => s,1,Dial(PJSIP/1002,45)\n same => n,Hangup()\n'))
        conf = server.render(self.items)
        self.assertIn('[1002](lan-endpoint)\ncontext=from-lan-quectel1\nauth=auth1002', conf)
        self.assertIn('[1001](lan-endpoint)\nauth=auth1001', conf)
        self.assertIn('[1003](lan-endpoint)\nauth=auth1003', conf)
        # a modem that rings nobody hangs up; a disabled modem takes its line context and ring branch away
        modems.update({'id': 'quectel1', 'ring': []})
        server.sync_incoming(self.items)
        self.assertTrue((server.ROOT / 'extensions.conf').read_text().endswith('[ring-quectel1]\nexten => s,1,Hangup()\n'))
        modems.update({'id': 'quectel1', 'enabled': False})
        server.sync_incoming(self.items)
        plan = (server.ROOT / 'extensions.conf').read_text()
        self.assertNotIn('quectel1', plan)
        self.assertNotIn('context=', server.render(self.items))


class DataTests(unittest.TestCase):
    def setUp(self):
        self.root = fresh('data')
        fakeusb.plug(self.root, '1-4')
        fakeusb.plug(self.root, '1-5')
        modems.sync()
        self.cli = Cli()
        panelapi.configure(cli=self.cli, sms=sms, modems=modems, calls=calls, metrics=metrics, diagnostics=diagnostics, eventlog=eventlog)
        panelapi.CACHE = panelapi.Cache()
        diagnostics.configure(self.cli, sms)
        calls.configure(self.cli, sms)
        diagnostics._cache = {}

    def test_sms_upgrade_and_threads(self):
        # a database from before several modems were supported
        c = sqlite3.connect(sms.DB)
        c.execute('CREATE TABLE messages (id TEXT PRIMARY KEY, direction TEXT, number TEXT, body TEXT, created REAL, status TEXT, detail TEXT DEFAULT "", source_ts TEXT DEFAULT "", bark_status TEXT DEFAULT "", attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0)')
        c.execute("INSERT INTO messages(id,direction,number,body,created,status) VALUES('old1','in','10086','旧短信',100,'received')")
        c.commit(); c.close()
        sms.init(); sms.init()
        with sms.connect() as c:
            self.assertEqual(c.execute('SELECT device FROM messages').fetchone()[0], 'quectel0')
            c.execute("INSERT INTO messages(id,direction,number,body,created,status) VALUES('old2','in','10086','x',101,'received')")   # what the previous backend would write after a rollback
            self.assertEqual(c.execute("SELECT device FROM messages WHERE id='old2'").fetchone()[0], 'quectel0')
        modems.add({'usb': '1-5', 'name': '副卡'})
        a = sms.incoming('10086', '余额 5 元', 't1', 'quectel1')
        self.assertEqual(sms.incoming('10086', '余额 5 元', 't1', 'quectel1'), a)            # the modem rereads the same message
        self.assertNotEqual(sms.incoming('10086', '余额 5 元', 't1', 'quectel0'), a)         # the same text on the other SIM is another message
        sms.incoming('+8613800138000', 'hi', 't2', 'quectel1')
        sms.incoming('13800138000', 'hi again', 't3', 'quectel1')
        t = panelapi.sms_threads()
        self.assertEqual([(x['device'], x['number'], x['count'], x['device_label'], x['device_active']) for x in t['threads']],
                         [('quectel1', '13800138000', 2, '副卡', True), ('quectel0', '10086', 3, '模组 1', True), ('quectel1', '10086', 1, '副卡', True)])
        self.assertEqual((t['total'], t['thread_total']), (6, 3))
        only = panelapi.sms_threads(device='quectel1')
        self.assertEqual(([x['number'] for x in only['threads']], only['total'], only['recent']['in']), (['13800138000', '10086'], 3, 3))
        self.assertEqual([m['body'] for m in panelapi.sms_messages('10086', device='quectel1')['messages']], ['余额 5 元'])
        self.assertEqual(len(panelapi.sms_messages('10086', device='quectel0')['messages']), 3)
        self.assertEqual(len(panelapi.sms_messages('10086')['messages']), 4)
        self.assertEqual(panelapi.sms_messages('10086', device='quectel1')['messages'][0]['device'], 'quectel1')
        csv = panelapi.sms_csv().splitlines()
        self.assertTrue(csv[0].endswith(',说明,模组') and csv[1].endswith(',模组 1') and csv[-1].endswith(',副卡'))
        filtered = panelapi.sms_csv(device='quectel1').splitlines()
        self.assertEqual((len(filtered), all(row.endswith(',副卡') for row in filtered[1:])), (4, True))
        self.assertEqual(panelapi.sms_messages('10086', device='quectel1')['messages'][0]['device_label'], '副卡')
        self.assertEqual(panelapi.sms_delete(key='10086', through=time.time() + 1, device='quectel1'), {'deleted': 1, 'skipped': 0})
        self.assertEqual(len(panelapi.sms_messages('10086')['messages']), 3)
        modems.update({'id': 'quectel1', 'enabled': False})
        disabled = panelapi.sms_threads(device='quectel1')['threads'][0]
        self.assertEqual((disabled['device_label'], disabled['device_active']), ('副卡', False))
        # messages of a modem that was removed stay readable under its id
        modems.remove('quectel1')
        gone = [x for x in panelapi.sms_threads()['threads'] if x['device'] == 'quectel1'][0]
        self.assertEqual((gone['device_label'], gone['device_active']), ('quectel1', False))

    def test_send_uses_the_chosen_modem(self):
        sms.init()
        seen, log = [], self.root / 'messages'
        log.write_text('')

        class Ami:
            def __init__(self, *_):
                pass

            def write(self, fields):
                seen.append(dict(fields))
                with log.open('a') as out:     # the other modem reports a send of its own at the same moment
                    out.write('[quectel0] Successfully sent SMS message 0x1\n')

            def read(self):
                return {'ActionID': seen[-1]['ActionID'], 'Response': 'Success'}

            def close(self):
                pass

        old = sms.AMI, sms.AMI_UP, sms.ASTLOG
        sms.AMI, sms.AMI_UP, sms.ASTLOG = Ami, True, log
        real = sms._confirm_sent
        sms._confirm_sent = lambda offset, device='quectel0', timeout=6.0: real(offset, device, 0.6)
        try:
            first = sms.send({'number': '10086', 'body': 'YE', 'id': 'a' * 32, 'device': 'quectel1'})
            second = sms.send({'number': '10086', 'body': 'YE', 'id': 'b' * 32})
            for bad in ('quectel', 'Quectel0', 'quectel0; x', 7):
                with self.assertRaises(ValueError):
                    sms.send({'number': '10086', 'body': 'YE', 'id': 'c' * 32, 'device': bad})
        finally:
            sms.AMI, sms.AMI_UP, sms.ASTLOG = old
            sms._confirm_sent = real
        self.assertEqual([s['Device'] for s in seen], ['quectel1', 'quectel0'])
        self.assertEqual(first['status'], 'queued')         # the log line of the other modem does not confirm this send
        self.assertEqual(second['status'], 'submitted')
        with sms.connect() as c:
            self.assertEqual(dict(c.execute('SELECT id,device FROM messages').fetchall()), {'a' * 32: 'quectel1', 'b' * 32: 'quectel0'})

    def test_notifications_name_the_modem_when_there_are_several(self):
        sms.CFG.write_text(json.dumps({'ami_user': 'x', 'ami_secret': 'y', 'bark_targets': [{'name': 'T', 'url': 'https://bark.invalid/key', 'enabled': True}]}))
        sms.init()
        pushes = []
        old = sms._post_bark
        sms._post_bark = lambda url, title, body, **extra: pushes.append(title) or True
        try:
            sms.incoming('95588', '您好', 'n1', 'quectel0')
            while sms.process_bark_once():
                pass
            self.assertEqual(pushes, ['收到短信 · 95588'])                  # one modem: titles as before
            modems.add({'usb': '1-5', 'name': '工作卡'})
            sms.incoming('95588', '您好', 'n2', 'quectel1')
            sms.incoming('10010', '您好', 'n3', 'quectel0')
            while sms.process_bark_once():
                pass
            self.assertEqual(sorted(pushes[1:]), ['收到短信 · 10010 · 模组 1', '收到短信 · 95588 · 工作卡'])
            del pushes[:]
            calls.save_settings({'notify_incoming': True})
            calls.handle_event({'Event': 'Newchannel', 'Channel': 'Quectel/quectel1-0100000001', 'ChannelState': '4', 'CallerIDNum': '13912345678'})
            deadline = time.time() + 3
            while not pushes and time.time() < deadline:
                time.sleep(0.02)
            self.assertEqual(pushes, ['来电 · 13912345678 · 工作卡'])
        finally:
            sms._post_bark = old

    def test_calls_by_modem(self):
        calls.CDR_DB = self.root / 'master.db'
        c = sqlite3.connect(calls.CDR_DB)
        c.execute('CREATE TABLE cdr (AcctId INTEGER PRIMARY KEY, ' + ', '.join(calls.CDR_COLUMNS) + ')')
        now = time.time()

        def leg(link, ago, channel, dstchannel, src, dst, lastdata, disposition, billsec=0):
            c.execute('INSERT INTO cdr(' + ', '.join(calls.CDR_COLUMNS) + ') VALUES(' + ','.join('?' * len(calls.CDR_COLUMNS)) + ')',
                      ('%.6f' % (now - ago), '0', '%.6f' % (now - ago + 10), '', src, dst, 'incoming-mobile', channel, dstchannel, 'Dial', lastdata, '10', str(billsec), disposition, link, link, ''))
        leg('A', 400, 'Quectel/quectel0-0100000001', 'PJSIP/1001-00000001', '13900000001', 's', 'PJSIP/1001,45', 'NO ANSWER')
        leg('B', 300, 'Quectel/quectel1-0100000002', 'PJSIP/1002-00000002', '13900000002', 's', 'PJSIP/1002,45', 'NO ANSWER')
        leg('C', 200, 'PJSIP/1002-00000003', 'Quectel/quectel1-0100000003', '1002', '10086', 'Quectel/quectel1/10086,60', 'ANSWERED', 8)
        leg('D', 100, 'PJSIP/1001-00000004', '', '1001', '10010', 'Quectel/quectel0/10010,60', 'NO ANSWER')
        c.commit(); c.close()
        everything = calls.query(50)
        self.assertEqual([(i['id'], i['device']) for i in everything['items']], [('D', None), ('C', 'quectel1'), ('B', 'quectel1'), ('A', 'quectel0')])
        self.assertEqual((everything['total'], everything['missed_week']), (4, 2))
        one = calls.query(50, device='quectel1')
        self.assertEqual(([i['id'] for i in one['items']], one['total'], one['missed_week']), (['C', 'B'], 2, 1))
        self.assertEqual(calls.query(50, kind='missed', device='quectel0')['items'][0]['id'], 'A')

    def test_signal_history_by_modem(self):
        # a history file from before several modems were supported
        c = sqlite3.connect(metrics.path())
        c.execute('CREATE TABLE samples(ts INTEGER PRIMARY KEY, dbm INTEGER, rsrp INTEGER, rsrq INTEGER, sinr INTEGER, registered INTEGER)')
        c.execute('INSERT INTO samples VALUES(1795363140,-60,-100,-12,10,1)')
        c.commit(); c.close()
        metrics.init(); metrics.init()
        now = 1795363200
        metrics.record({'dbm': -61, 'rsrp': -99, 'registered': True}, now)
        metrics.record({'dbm': -80, 'rsrp': -118, 'registered': False}, now, 'quectel1')
        with metrics.connect() as c:           # what the previous backend would write after a rollback
            c.execute('INSERT OR REPLACE INTO samples(ts,dbm,rsrp,rsrq,sinr,registered) VALUES(?,?,?,?,?,?)', (now + 60, -62, -98, -11, 9, 1))
        first, second = metrics.series(1, now + 60), metrics.series(1, now + 60, device='quectel1')
        self.assertEqual(([p['rsrp'] for p in first['points']], first['device']), ([-100, -99, -98], 'quectel0'))
        self.assertEqual(([(p['rsrp'], p['registered']) for p in second['points']], second['latest']['dbm']), ([(-118, False)], -80))

    def test_status_and_repair_address_one_modem(self):
        modems.add({'usb': '1-5'})
        self.cli.states['quectel1'] = 'Not connected'
        a, b = diagnostics.status(True), diagnostics.status(True, device='quectel1')
        self.assertEqual((a['device'], a['ready'], a['usb_control'], b['device'], b['ready'], b['state']), ('quectel0', True, True, 'quectel1', False, 'Not connected'))
        fakeusb.unplug(self.root, '1-5')
        modems.sync()
        self.assertEqual(diagnostics.status(True, device='quectel1')['usb_control'], False)
        (diagnostics.DATA / 'watchdog-host-health.json').write_text(json.dumps({'checked_at': time.time(), 'watchdog_state': 'healthy', 'watchdog_checked_at': 5,
            'modems': {'quectel0': {'state': 'healthy', 'checked_at': 5}, 'quectel1': {'state': 'unhealthy:', 'checked_at': 7}}}))
        self.assertEqual((diagnostics.status(device='quectel1')['host']['watchdog_state'], diagnostics.status()['host']['watchdog_state']), ('unhealthy:', 'healthy'))
        with self.assertRaises(diagnostics.RepairConflict):
            diagnostics.start_repair(reboot_only=True, device='quectel1')  # no spare port
        fakeusb.plug(self.root, '1-5')
        modems.sync()
        self.cli.states['quectel1'] = 'Free'
        with patch.object(modem, 'exchange', return_value='\r\nOK\r\n') as exchange, patch.object(diagnostics, 'notify'), \
                patch.object(diagnostics, 'time', wraps=time) as clock:
            clock.monotonic.side_effect = (0, 5, 20)
            clock.sleep.return_value = None
            job = diagnostics.start_repair(reboot_only=True, device='quectel1')
            deadline = time.monotonic() + 2
            while diagnostics.job_status()['state'] == 'running' and time.monotonic() < deadline:
                threading.Event().wait(.01)
            exchange.assert_called_once_with('AT+CFUN=1,1', 8.0, 'quectel1')
            self.assertEqual(diagnostics.job_status()['state'], 'success')
        self.assertEqual(job['device'], 'quectel1')
        self.assertFalse(any('quectel cmd' in c for c in self.cli.commands))
        self.assertFalse([c for c in self.cli.commands if 'quectel0' in c and ('CFUN' in c or 'restart' in c)])
        self.assertTrue((diagnostics.DATA / 'watchdog-recoveries-quectel1').read_text().endswith(' manual\n'))
        self.assertFalse((diagnostics.DATA / 'watchdog-recoveries').exists())
        with eventlog.connect() as c:
            self.assertEqual([r[0] for r in c.execute('SELECT device FROM incidents')], ['quectel1'])


    def test_a_call_on_another_modem_does_not_block_this_one(self):
        call = 'Quectel/quectel0-0100000001!incoming-mobile!s!3!Up!Dial!PJSIP/1001,45!13900000001!!!3!12!PJSIP/1001-00000001!1.1'
        leg = 'PJSIP/1001-00000001!from-lan!!1!Up!AppDial!(Outgoing Line)!1001!!!3!12!Quectel/quectel0-0100000001!1.2'
        # one modem: any channel at all means hands off, as it always did ("1 active channel" included)
        self.cli.channels = [leg]
        p = diagnostics.status(True)
        self.assertEqual((p['active_channels'], p['own_channels'], p['safe_to_repair']), (1, 1, False))
        self.assertNotIn('core show channels concise', self.cli.commands)
        modems.add({'usb': '1-5'})
        self.cli.channels = [call, leg]
        a, b = diagnostics.status(True, device='quectel0'), diagnostics.status(True, device='quectel1')
        self.assertEqual((a['active_channels'], a['own_channels'], a['safe_to_repair']), (2, 1, False))
        self.assertEqual((b['active_channels'], b['own_channels'], b['safe_to_repair']), (2, 0, True))
        with self.assertRaises(diagnostics.RepairConflict):
            diagnostics.start_repair(reboot_only=True, device='quectel0')
        for detail in ('', 'No such command', leg, leg + '\n' + leg):
            diagnostics.configure(lambda cmd: detail if cmd == 'core show channels concise' else self.cli(cmd), sms)
            probe = diagnostics.probe('quectel1')
            self.assertEqual((probe['own_channels'], probe['safe_to_repair']), (None, False), detail)
        # when the channel list cannot be read the answer is "unknown", which is not safe
        real = self.cli.__call__
        def broken(command):
            if command == 'core show channels concise':
                raise RuntimeError('x')
            return real(command)
        diagnostics.configure(broken, sms)
        self.assertEqual((diagnostics.status(True, device='quectel1')['own_channels'], diagnostics.status(True, device='quectel1')['safe_to_repair']), (None, False))

    def test_journal_by_modem(self):
        # a journal from before several modems were supported
        c = sqlite3.connect(eventlog.DATA / 'ec20-incidents.sqlite3')
        c.executescript('''CREATE TABLE incidents(id TEXT PRIMARY KEY, source TEXT NOT NULL, status TEXT NOT NULL, detected_at REAL, confirmed_at REAL,
            repair_started_at REAL, resolved_at REAL, last_seen_at REAL NOT NULL, reason_code TEXT NOT NULL, reason TEXT NOT NULL, checks INTEGER NOT NULL DEFAULT 1,
            evidence TEXT NOT NULL DEFAULT '{}', quality TEXT NOT NULL DEFAULT 'observed', external_key TEXT UNIQUE);
            INSERT INTO incidents(id,source,status,detected_at,resolved_at,last_seen_at,reason_code,reason) VALUES('old','automatic','recovered',1000,1600,1600,'channel_disconnected','x');''')
        c.commit(); c.close()
        bad = {'state': 'Not connected', 'voice': False, 'sms': False}
        eventlog.observe('unhealthy', 1, bad, now=5000)                                  # first modem
        eventlog.observe('unhealthy', 3, bad, now=5060, device='quectel1')               # second modem: its own incident
        eventlog.observe('healthy', 0, {}, now=5120)                                     # the first one is back
        eventlog.action('channel', '自动修复：channel', device='quectel1', now=5130)
        with eventlog.connect(True) as c:
            rows = c.execute('SELECT device,status,checks FROM incidents ORDER BY rowid').fetchall()
            c.execute("INSERT INTO incidents(id,source,status,last_seen_at,reason_code,reason) VALUES('by-2.2','manual','recovered',6000,'manual_operation','y')")   # written by the previous backend after a rollback
        self.assertEqual([tuple(r) for r in rows], [('quectel0', 'recovered', 1), ('quectel0', 'transient', 1), ('quectel1', 'repairing', 3)])
        everything, second = eventlog.query(), eventlog.query(device='quectel1')
        self.assertEqual((everything['total'], everything['devices'], second['total'], second['items'][0]['device'], second['counts']['repairing'], second['counts']['recovered']),
                         (4, ['quectel0', 'quectel1'], 1, 'quectel1', 1, 0))
        self.assertEqual(eventlog.query(status='open')['items'][0]['device'], 'quectel1')
        modems.add({'usb': '1-5', 'name': '副卡'})
        lines = eventlog.csv_export(labels=panelapi._labels()).splitlines()
        self.assertTrue(lines[0].endswith(',证据类型,模组') and lines[1].endswith(',模组 1') and any(line.endswith(',副卡') for line in lines))
        self.assertTrue(eventlog.csv_export(device='quectel1', labels={'quectel0': 'a'}).splitlines()[0].endswith(',模组'))
        # the availability of each modem counts its own incidents only
        whole, first, other = (panelapi.availability(1, now=5200, device=d) for d in (None, 'quectel0', 'quectel1'))
        self.assertEqual((first['downtime_seconds'], other['downtime_seconds'], whole['downtime_seconds']), (720, 140, 800))   # the old incident was the first modem's
        # the watchdog's command line: the modem is optional and checked
        import contextlib, io
        saved = sys.argv
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                sys.argv = ['eventlog.py', 'observe', '--device', 'quectel1', 'healthy', '0']
                eventlog.main()
                sys.argv = ['eventlog.py', 'observe', 'unhealthy', '1', 'Not connected']
                eventlog.main()
            sys.argv = ['eventlog.py', 'action', '--device', 'quectel0; rm', 'channel', 'requested', 'x']
            with self.assertRaises(SystemExit):
                eventlog.main()
        finally:
            sys.argv = saved
        self.assertEqual([(r['device'], r['status']) for r in eventlog.query(status='open')['items']], [('quectel0', 'observing')])
        self.assertEqual(eventlog.query(device='quectel1', status='recovered')['total'], 1)


class HttpFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = fresh('http')
        calls.CDR_DB = cls.root / 'master.db'
        fakeusb.plug(cls.root, '1-4')
        fakeusb.plug(cls.root, '1-5')
        modems.sync()
        (server.DATA / 'panel-pjsip-base.conf').write_text('[transport-udp]\ntype=transport\nprotocol=udp\nbind=0.0.0.0:5060\n')
        (server.ROOT / 'pjsip.conf').write_text('[transport-udp]\ntype=transport\n')
        (server.ROOT / 'modules.conf').write_text('[modules]\nload=func_db.so\n')
        (server.DATA / 'panel-extensions.json').write_text(json.dumps([{'number': '1001', 'name': 'a', 'password': 'seed-password-1001'},
                                                                      {'number': '1002', 'name': 'b', 'password': 'seed-password-1002'}]))
        sms.init()
        metrics.init()
        server.AUTH = {'username': 'admin', 'password': PASSWORD}
        cls.cli = Cli()
        server.cli = cls.cli
        diagnostics.configure(cls.cli, sms)
        calls.configure(cls.cli, sms)
        server.sync_quectel()
        server.sync_incoming(server.load())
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
        self.cli.busy = False
        del self.cli.commands[:]
        self.c = Client(self.port)
        self.c.login()


class RemovalTests(HttpFixture):
    def test_replacement_does_not_inherit_a_line_or_history(self):
        def post(action, **values):
            return self.c.call_json('POST', '/api/modems/' + action, values)

        self.assertEqual(post('add', usb='1-5')[2]['id'], 'quectel1')
        self.assertEqual(self.c.call_json('POST', '/api/extensions/save', {'number': '1002', 'name': 'b', 'line': 'quectel1'})[0], 200)
        self.assertEqual(post('update', id='quectel1', enabled=False)[0], 200)
        self.assertEqual(post('delete', id='quectel0')[0], 400)
        self.assertEqual(post('update', id='quectel1', enabled=True)[0], 200)
        self.assertEqual(server.load()[1]['line'], 'quectel1')
        eventlog.observe('unhealthy', 3, {'state': 'Not connected'}, device='quectel1')
        self.assertEqual(post('delete', id='quectel1')[0], 200)
        self.assertNotIn('line', server.load()[1])
        # Earlier installations may also have retained samples, CDRs or messages for other removed ids.
        metrics.record({'dbm': -90}, device='quectel2')
        with calls.connect() as c:
            c.execute('CREATE TABLE cdr (AcctId INTEGER PRIMARY KEY, ' + ', '.join(calls.CDR_COLUMNS) + ')')
            c.execute("INSERT INTO cdr(dstchannel) VALUES('Quectel/quectel3-1234')")
        sms.incoming('10086', 'old', device='quectel4')
        fakeusb.plug(self.root, '1-6')
        s, _, body = post('add', usb='1-6', name='replacement')
        self.assertEqual((s, body.get('id')), (200, 'quectel5'))
        line = self.c.call_json('GET', '/api/extensions')[2]['extensions'][1]
        self.assertEqual((line['line'], line['line_chosen']), ('quectel0', False))
        self.assertNotIn('context=from-lan-quectel', (server.ROOT / 'pjsip.conf').read_text())
        self.assertEqual(self.c.call_json('GET', '/api/incidents')[2]['items'][0]['device_label'], 'quectel1')
        self.assertEqual(self.c.call_json('GET', '/api/signal?device=quectel5')[2]['points'], [])


class HttpTests(HttpFixture):
    def test_1_list_add_change(self):
        anon = Client(self.port)
        self.assertEqual(anon.call('GET', '/api/modems', auth=False)[0], 401)
        for path in ('/api/modems/add', '/api/modems/update', '/api/modems/delete'):
            self.assertEqual(anon.call('POST', path, {'id': 'quectel0'}, auth=False, csrf=False)[0], 401)
            self.assertEqual(self.c.call('POST', path, {'id': 'quectel0'}, csrf=False)[0], 403)
        s, _, b = self.c.call_json('GET', '/api/modems')
        self.assertEqual((s, [m['id'] for m in b['modems']], [d['usb'] for d in b['detected']]), (200, ['quectel0'], ['1-5']))
        first = b['modems'][0]
        self.assertEqual((first['label'], first['present'], first['default'], first['live']['ready'], first['live']['provider']), ('模组 1', True, True, True, 'CHINA MOBILE'))
        self.assertNotIn('imei', first['live'])
        # never while a call is up, or while that cannot be told
        self.cli.busy = True
        s, _, b = self.c.call_json('POST', '/api/modems/add', {'usb': '1-5'})
        self.assertEqual(s, 409)
        self.assertEqual(modems.ids(), ['quectel0'])
        self.cli.busy = False
        self.assertEqual(self.c.call_json('POST', '/api/modems/add', {'usb': '1-9'})[0], 400)
        s, _, b = self.c.call_json('POST', '/api/modems/add', {'usb': '1-5', 'name': '副卡', 'ring': ['1002']})
        self.assertEqual((s, b['id'], [m['label'] for m in b['modems']], b['detected']), (200, 'quectel1', ['模组 1', '副卡'], []))
        self.assertIn('quectel reload gracefully', self.cli.commands)
        self.assertIn('dialplan reload', self.cli.commands)
        self.assertIn('[quectel1]\ndata=', (server.ROOT / 'quectel.conf').read_text())
        self.assertIn('[ring-quectel1]\nexten => s,1,Dial(PJSIP/1002,45)', (server.ROOT / 'extensions.conf').read_text())
        del self.cli.commands[:]
        # a new name does not touch the driver; it is allowed during a call
        self.cli.busy = True
        s, _, b = self.c.call_json('POST', '/api/modems/update', {'id': 'quectel1', 'name': '工作卡', 'ring': None})
        self.assertEqual((s, b['modems'][1]['label'], b['modems'][1]['ring']), (200, '工作卡', None))
        self.assertNotIn('quectel reload gracefully', self.cli.commands)
        self.assertNotIn('ring-quectel1', (server.ROOT / 'extensions.conf').read_text())
        self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel1', 'enabled': False})[0], 409)
        self.cli.busy = False
        self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel1', 'name': 'x' * 30})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel5'})[0], 400)
        # other ports for a running modem: the configuration file stays the same, the driver reconnects that modem only
        del self.cli.commands[:]
        s, _, b = self.c.call_json('POST', '/api/modems/update', {'id': 'quectel1', 'data': 3, 'audio': 1, 'side': 2})
        self.assertEqual((s, b['modems'][1]['data'], modems.NODES.joinpath('quectel1-data').read_text()), (200, 3, '188:7'))
        self.assertIn('quectel restart gracefully quectel1', self.cli.commands)
        self.assertNotIn('quectel reload gracefully', self.cli.commands)
        self.assertFalse([c for c in self.cli.commands if c.startswith('quectel restart') and 'quectel0' in c])
        self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel1', 'data': 2, 'audio': 1, 'side': 3})[0], 200)
        # the default modem: used by requests that name none and by extensions without a line of their own; allowed during a call
        self.cli.busy = True
        del self.cli.commands[:]
        s, _, b = self.c.call_json('POST', '/api/modems/update', {'id': 'quectel1', 'default': True})
        self.assertEqual((s, [(m['id'], m['default']) for m in b['modems']]), (200, [('quectel1', True), ('quectel0', False)]))
        self.cli.busy = False
        self.assertNotIn('quectel reload gracefully', self.cli.commands)
        self.assertEqual(self.c.call_json('GET', '/api/device')[2]['name'], 'quectel1')
        plan = (server.ROOT / 'extensions.conf').read_text()
        self.assertIn('[from-lan]\nexten => 600,1,Answer()', plan)
        self.assertIn('exten => _X.,1,Dial(Quectel/quectel1/${EXTEN},60)\n same => n,Hangup()\nexten => _+X.,1,Dial(Quectel/quectel1/${EXTEN},60)\n same => n,Hangup()\n[incoming-mobile]', plan)
        self.assertEqual(self.c.call_json('GET', '/api/extensions')[2]['extensions'][0]['line'], 'quectel1')
        self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel0', 'default': False})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/modems/update', {'id': 'quectel0', 'default': True})[0], 200)
        self.assertEqual(modems.default_id(), 'quectel0')
        # incidents and availability can be asked per modem
        eventlog.observe('unhealthy', 3, {'state': 'Not connected'}, device='quectel1')
        s, _, b = self.c.call_json('GET', '/api/incidents?device=quectel1')
        self.assertEqual((s, [(i['device'], i['device_label']) for i in b['items']], self.c.call_json('GET', '/api/incidents?device=quectel0')[2]['items']), (200, [('quectel1', '工作卡')], []))
        self.assertEqual((self.c.call_json('GET', '/api/availability?device=quectel0')[2]['downtime_seconds'], self.c.call_json('GET', '/api/incidents?device=x')[0]), (0, 400))
        self.assertIn('工作卡', self.c.call('GET', '/api/incidents.csv')[2].decode())
        eventlog.observe('healthy', 0, {}, device='quectel1')

    def test_2_requests_address_a_modem(self):
        self.assertEqual(modems.ids(), ['quectel0', 'quectel1'])
        self.cli.states['quectel1'] = 'Not connected'
        s, _, b = self.c.call_json('GET', '/api/device?device=quectel1')
        self.assertEqual((s, b['name'], b['state']), (200, 'quectel1', 'Not connected'))
        self.assertEqual(self.c.call_json('GET', '/api/device')[2]['name'], 'quectel0')
        for path in ('/api/device?device=quectel5', '/api/diagnostics?device=nope', '/api/cellular?device=quectel9', '/api/signal?device=x', '/api/esim?device=quectel5', '/api/raw?device=quectel5'):
            self.assertEqual(self.c.call_json('GET', path)[0], 400, path)
        self.assertEqual(self.c.call_json('GET', '/api/diagnostics?device=quectel1')[2]['ready'], False)
        self.assertEqual(self.c.call_json('GET', '/api/raw?name=device&device=quectel1')[2]['command'], 'quectel show device state quectel1')
        metrics.record({'dbm': -70, 'rsrp': -110, 'registered': True}, device='quectel1')
        self.assertEqual((self.c.call_json('GET', '/api/signal?hours=1&device=quectel1')[2]['points'][0]['rsrp'], self.c.call_json('GET', '/api/signal?hours=1')[2]['points']), (-110, []))
        sent = []
        old = modem.exchange
        modem.exchange = lambda command, timeout=3.0, device=None: sent.append(device) or '\r\n+QCSQ: "LTE",-62,-102,66,-18\r\n\r\nOK\r\n'
        try:
            s, _, b = self.c.call_json('GET', '/api/cellular?fresh=1&device=quectel1')
        finally:
            modem.exchange = old
        self.assertEqual((s, b['device'], b['port'], set(sent)), (200, 'quectel1', str(modems.NODES / 'quectel1-side'), {'quectel1'}))
        self.assertEqual(self.c.call_json('POST', '/api/repair', {'device': 'quectel5'})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/sms/send', {'number': '10086', 'body': 'x', 'id': 'd' * 32, 'device': 'quectel5'})[0], 400)
        sms.incoming('10086', 'a', 'h1', 'quectel0')
        sms.incoming('10086', 'b', 'h2', 'quectel1')
        with patch.object(sms, 'send', return_value={'status': 'queued'}) as send:
            for device in ('', None, [], ['quectel0', 'quectel1']):
                data = {'number': '10086', 'device': device}
                self.assertEqual(self.c.call_json('POST', '/api/sms/send', {**data, 'body': 'x', 'id': 'd' * 32})[0], 400)
                self.assertEqual(self.c.call_json('POST', '/api/sms/delete', {**data, 'through': time.time() + 5})[0], 400)
            send.assert_not_called()
        s, _, b = self.c.call_json('GET', '/api/sms/threads?device=quectel1')
        self.assertEqual((s, [(t['device'], t['count']) for t in b['threads']]), (200, [('quectel1', 1)]))
        self.assertEqual(len(self.c.call_json('GET', '/api/sms/threads')[2]['threads']), 2)
        self.assertEqual([m['body'] for m in self.c.call_json('GET', '/api/sms/messages?number=10086&device=quectel1')[2]['messages']], ['b'])
        self.assertEqual(self.c.call_json('GET', '/api/sms/messages?number=10086&device=bad')[0], 400)
        s, _, b = self.c.call_json('POST', '/api/sms/delete', {'number': '10086', 'through': time.time() + 5, 'device': 'quectel1'})
        self.assertEqual((s, b['deleted']), (200, 1))
        self.assertEqual(len(self.c.call_json('GET', '/api/sms/threads')[2]['threads']), 1)

    def test_3_extension_lines(self):
        s, _, b = self.c.call_json('GET', '/api/extensions')
        self.assertEqual((s, [(l['id'], l['default']) for l in b['lines']], [(e['number'], e['line'], e['line_chosen']) for e in b['extensions']]),
                         (200, [('quectel0', True), ('quectel1', False)], [('1001', 'quectel0', False), ('1002', 'quectel0', False)]))
        self.assertEqual(self.c.call_json('POST', '/api/extensions/save', {'number': '1002', 'name': 'b', 'line': 'quectel5'})[0], 400)
        self.assertEqual(self.c.call_json('POST', '/api/extensions/save', {'number': '1002', 'name': 'b', 'line': 'quectel1'})[0], 200)
        self.assertIn('[1002](lan-endpoint)\ncontext=from-lan-quectel1\n', (server.ROOT / 'pjsip.conf').read_text())
        self.assertIn('[from-lan-quectel1]', (server.ROOT / 'extensions.conf').read_text())
        self.assertEqual(self.c.call_json('POST', '/api/extensions/save', {'number': '1002', 'name': 'bb'})[0], 200)        # line kept when not sent
        e = self.c.call_json('GET', '/api/extensions')[2]['extensions'][1]
        self.assertEqual((e['name'], e['line'], e['line_label'], e['line_chosen']), ('bb', 'quectel1', '工作卡', True))
        self.assertNotIn('line', self.c.call_json('GET', '/api/extensions/secret?number=1001')[2])
        # removing the modem puts the extension back on the default line
        s, _, b = self.c.call_json('POST', '/api/modems/delete', {'id': 'quectel1'})
        self.assertEqual((s, [m['id'] for m in b['modems']], [d['usb'] for d in b['detected']]), (200, ['quectel0'], ['1-5']))
        self.assertNotIn('quectel1', (server.ROOT / 'extensions.conf').read_text() + (server.ROOT / 'pjsip.conf').read_text() + (server.ROOT / 'quectel.conf').read_text())
        self.assertEqual(self.c.call_json('GET', '/api/extensions')[2]['extensions'][1]['line'], 'quectel0')
        self.assertEqual(self.c.call_json('POST', '/api/modems/delete', {'id': 'quectel0'})[0], 400)
        self.assertEqual(self.c.call_json('GET', '/api/device?device=quectel1')[0], 400)
        # an extension can go back to the default line explicitly
        self.assertEqual(self.c.call_json('POST', '/api/extensions/save', {'number': '1002', 'name': 'bb', 'line': None})[0], 200)
        self.assertNotIn('line', [e for e in server.load() if e['number'] == '1002'][0])


if __name__ == '__main__':
    unittest.main()
