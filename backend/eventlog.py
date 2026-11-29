"""Persistent EC20 incident journal, independent of SMS contents and secrets."""
import argparse
from contextlib import contextmanager
import csv
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

DATA = Path(os.environ.get('EC20_EVENT_DATA', '/var/lib/asterisk/db'))
OPEN = ('observing', 'confirmed', 'repairing', 'waiting', 'failed')
SAFE_FIELDS = ('state', 'registration', 'signal', 'provider', 'voice', 'sms', 'active_channels', 'modem_calls', 'tasks', 'commands', 'usb_audio', 'usb_control')
LABELS = {'observing': '待确认', 'confirmed': '异常已确认', 'repairing': '等待修复结果', 'waiting': '暂缓修复', 'failed': '需要检查', 'recovered': '已恢复', 'transient': '短暂异常已恢复', 'historical_unknown': '历史结果未知'}
ACTIONS = {'channel': '通道重连', 'modem': '模块重启', 'container': '服务重启', 'manual': '面板修复', 'deferred': '暂缓修复', 'rate_limit': '达到恢复次数限制', 'cooldown': '恢复冷却中', 'recovered': '确认恢复', 'detected': '发现异常', 'confirmed': '确认异常', 'reason_changed': '症状变化', 'failed': '恢复未完成', 'interrupted': '修复中断'}


def snapshot(value):
    return {k: (v[:160] if isinstance(v, str) else v) for k, v in value.items() if k in SAFE_FIELDS and isinstance(v, (str, bool, int, float, type(None)))}


@contextmanager
def connect(write=False):
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / 'ec20-incidents.sqlite3'
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    os.chmod(path, 0o600)
    c.execute('PRAGMA busy_timeout=5000')
    c.executescript('''
    CREATE TABLE IF NOT EXISTS incidents(
      id TEXT PRIMARY KEY, source TEXT NOT NULL, status TEXT NOT NULL,
      detected_at REAL, confirmed_at REAL, repair_started_at REAL, resolved_at REAL,
      last_seen_at REAL NOT NULL, reason_code TEXT NOT NULL, reason TEXT NOT NULL,
      checks INTEGER NOT NULL DEFAULT 1, evidence TEXT NOT NULL DEFAULT '{}',
      quality TEXT NOT NULL DEFAULT 'observed', external_key TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS incident_actions(
      id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, at REAL NOT NULL,
      source TEXT NOT NULL, action TEXT NOT NULL, result TEXT NOT NULL, message TEXT NOT NULL,
      external_key TEXT UNIQUE);
    CREATE INDEX IF NOT EXISTS incident_order ON incidents(last_seen_at DESC);
    CREATE INDEX IF NOT EXISTS action_incident ON incident_actions(incident_id,at);
    CREATE TABLE IF NOT EXISTS journal_meta(key TEXT PRIMARY KEY,value TEXT);
    ''')
    # the modem an incident is about; entries from before several modems were supported belong to the first one
    if 'device' not in [r[1] for r in c.execute('PRAGMA table_info(incidents)')]:
        c.execute("ALTER TABLE incidents ADD COLUMN device TEXT NOT NULL DEFAULT 'quectel0'")
    try:
        if write:
            c.execute('BEGIN IMMEDIATE')
        yield c
        if write:
            c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def current(c, device='quectel0'):
    """The open incident of a modem; every modem has its own."""
    return c.execute("SELECT * FROM incidents WHERE quality='observed' AND status IN (?,?,?,?,?) AND device=? ORDER BY last_seen_at DESC LIMIT 1", OPEN + (device,)).fetchone()


def add_action(c, ident, at, source, action, result, message, external_key=None):
    # Identical waiting messages should not create a row each minute.
    last = c.execute('SELECT * FROM incident_actions WHERE incident_id=? ORDER BY id DESC LIMIT 1', (ident,)).fetchone()
    if not external_key and last and last['action'] == action and last['message'] == message and action in ('deferred', 'cooldown', 'rate_limit'):
        return
    c.execute('INSERT OR IGNORE INTO incident_actions(incident_id,at,source,action,result,message,external_key) VALUES(?,?,?,?,?,?,?)',
              (ident, at, source, action, result, message[:500], external_key))


def create(c, now, source, code, reason, evidence, ident=None, quality='observed', external_key=None, detected=True, device='quectel0'):
    ident = ident or uuid.uuid4().hex
    c.execute('INSERT OR IGNORE INTO incidents(id,source,status,detected_at,last_seen_at,reason_code,reason,evidence,quality,external_key,device) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
              (ident, source, 'observing' if quality == 'observed' else 'historical_unknown', now if detected else None, now, code, reason[:500], json.dumps(snapshot(evidence), ensure_ascii=False), quality, external_key, device))
    return ident


def classify(p):
    if p.get('usb_control') is False or p.get('usb_audio') is False:
        return 'usb_missing', '模块控制或音频 USB 设备未识别；需检查 USB、供电，尚不能确定硬件根因'
    state = p.get('state', '')
    if 'not registered' in state.lower():
        return 'registration_lost', '模块未注册语音网络；需结合 LTE/IMS 和运营商状态进一步判断'
    if 'not connected' in state.lower():
        return 'channel_disconnected', '模块通道未连接或正在重新连接'
    return 'channel_not_ready', '电话或短信通道未就绪，或状态无法完整读取'


def observe(health, checks=1, p=None, now=None, device='quectel0'):
    now = time.time() if now is None else now
    p = snapshot(p or {})
    with connect(True) as c:
        row = current(c, device)
        healthy = health == 'healthy' or (health == 'busy' and str(p.get('registration', '')).startswith('Registered') and p.get('voice') and p.get('sms'))
        if healthy:
            if row:
                state = 'recovered' if row['confirmed_at'] or row['repair_started_at'] else 'transient'
                message = '本次检查确认电话短信通道恢复就绪；此时间为检测确认时间，实际通话和短信送达仍需测试'
                if now - row['last_seen_at'] > 180:
                    message += '；期间存在监测间隔，实际恢复时间无法精确确定'
                c.execute('UPDATE incidents SET status=?,resolved_at=?,last_seen_at=? WHERE id=?', (state, now, now, row['id']))
                add_action(c, row['id'], now, 'automatic', 'recovered', 'verified', message)
            return
        if health == 'busy':
            return  # Normal calls and SMS are not faults.
        if health == 'service_down':
            code, reason = 'service_unavailable', '电话短信容器未运行或无法查询；未擅自启动，以尊重手动停机'
        elif health == 'unknown':
            code, reason = 'state_unknown', '无法读取完整通话/短信状态，为避免中断业务，暂不强制重启'
        else:
            code, reason = classify(p)
        if not row:
            ident = create(c, now, 'automatic', code, reason, p, device=device)
            add_action(c, ident, now, 'automatic', 'detected', 'observed', reason)
            row = c.execute('SELECT * FROM incidents WHERE id=?', (ident,)).fetchone()
        elif row['reason_code'] != code:
            add_action(c, row['id'], now, 'automatic', 'reason_changed', 'observed', reason)
        state = row['status']
        confirmed = row['confirmed_at']
        if checks >= 3 and not confirmed:
            confirmed = now
            state = 'confirmed'
            add_action(c, row['id'], now, 'automatic', 'confirmed', 'observed', '连续三次检查异常，达到告警阈值')
        c.execute('UPDATE incidents SET last_seen_at=?,checks=?,reason_code=?,reason=?,evidence=?,confirmed_at=?,status=? WHERE id=?',
                  (now, max(checks, row['checks']), code, reason, json.dumps(p, ensure_ascii=False), confirmed, state, row['id']))


def action(action_name, message, result='requested', source='automatic', p=None, ident=None, now=None, device='quectel0'):
    now = time.time() if now is None else now
    with connect(True) as c:
        row = c.execute('SELECT * FROM incidents WHERE id=?', (ident,)).fetchone() if ident else current(c, device)
        if not row:
            code, reason = classify(p or {})
            if source == 'manual' and (p or {}).get('state') == 'Free':
                code, reason = 'manual_operation', '用户主动执行模块维护；操作前电话短信通道就绪'
            ident = create(c, now, source, code, reason, p or {}, ident=ident, device=device)
            row = c.execute('SELECT * FROM incidents WHERE id=?', (ident,)).fetchone()
        ident = row['id']
        state = row['status']
        started = row['repair_started_at']
        resolved = row['resolved_at']
        if action_name in ('channel', 'modem', 'container', 'manual'):
            state, started = 'repairing', started or now
        elif action_name in ('deferred', 'cooldown'):
            state = 'waiting'
        elif action_name in ('rate_limit', 'failed', 'interrupted'):
            state = 'failed'
        elif action_name == 'recovered':
            state, resolved = 'recovered', now
        c.execute('UPDATE incidents SET status=?,repair_started_at=?,resolved_at=?,last_seen_at=? WHERE id=?', (state, started, resolved, now, ident))
        add_action(c, ident, now, source, action_name, result, message)
        return ident


def query(limit=50, offset=0, status='all', source='all', device=None):
    """Incidents, newest first. device limits the list and the counters to one modem."""
    if not 1 <= limit <= 5000 or not 0 <= offset <= 1000000 or status not in ('all', 'open', 'recovered', 'failed', 'historical') or source not in ('all', 'automatic', 'manual', 'historical'):
        raise ValueError('日志查询参数不正确')
    where, params = [], []
    if device:
        where.append('device=?')
        params.append(device)
    if status == 'open':
        where.append("status IN ('observing','confirmed','repairing','waiting','failed') AND quality='observed'")
    elif status == 'recovered':
        where.append("status IN ('recovered','transient')")
    elif status == 'failed':
        where.append("status='failed'")
    elif status == 'historical':
        where.append("quality<>'observed'")
    if source != 'all':
        where.append('source=?')
        params.append(source)
    clause = ' WHERE ' + ' AND '.join(where) if where else ''
    with connect() as c:
        total = c.execute('SELECT count(*) FROM incidents'+clause, params).fetchone()[0]
        rows = [dict(r) for r in c.execute('SELECT * FROM incidents'+clause+' ORDER BY coalesce(detected_at,last_seen_at) DESC LIMIT ? OFFSET ?', params+[limit, offset])]
        for row in rows:
            row['evidence'] = json.loads(row['evidence'])
            row['status_label'] = LABELS.get(row['status'], row['status'])
            row['duration_seconds'] = max(0, (row['resolved_at'] or time.time())-row['detected_at']) if row['detected_at'] and (row['quality'] == 'observed' or row['resolved_at']) else None
            row['repair_seconds'] = max(0, row['resolved_at']-row['repair_started_at']) if row['resolved_at'] and row['repair_started_at'] else None
            row['actions'] = [dict(a) for a in c.execute('SELECT at,source,action,result,message FROM incident_actions WHERE incident_id=? ORDER BY at,id', (row['id'],))]
            for a in row['actions']:
                a['label'] = ACTIONS.get(a['action'], a['action'])
        mine, who = (' AND device=?', [device]) if device else ('', [])
        counts = {k: c.execute('SELECT count(*) FROM incidents WHERE status=?' + mine, [k] + who).fetchone()[0] for k in LABELS}
        devices = [r[0] for r in c.execute('SELECT DISTINCT device FROM incidents ORDER BY device')]
    return {'items': rows, 'total': total, 'limit': limit, 'offset': offset, 'counts': counts, 'devices': devices, 'checked_at': time.time()}


def csv_export(status='all', source='all', device=None, labels=None):
    """labels: {modem id: name}. The modem column appears once the journal, or the gateway, knows more than one modem."""
    result = query(5000, 0, status, source, device)
    rows, labels = result['items'], labels or {}
    several = len(set(result['devices']) | set(labels)) > 1
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['发现时间(北京时间)', '确认异常时间', '来源', '状态', '异常症状/原因', '首次修复时间', '确认恢复时间', '异常持续秒数', '修复耗时秒数', '修复过程', '证据类型'] + (['模组'] if several else []))
    def stamp(t):
        return time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(t+8*3600)) if t else '未记录'
    for row in rows:
        values = [stamp(row['detected_at']), stamp(row['confirmed_at']), row['source'], row['status_label'], row['reason'], stamp(row['repair_started_at']), stamp(row['resolved_at']),
                  int(row['duration_seconds']) if row['duration_seconds'] is not None else '', int(row['repair_seconds']) if row['repair_seconds'] is not None else '',
                  '；'.join(stamp(a['at'])+' '+a['label']+' '+a['message'] for a in row['actions']), row['quality']]
        if several:
            values.append(labels.get(row['device'], row['device']))
        writer.writerow(["'"+v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v for v in values])
    return '\ufeff'+out.getvalue()


def import_history():
    """Import only persisted evidence. Do not invent missing recovery times."""
    with connect(True) as c:
        if c.execute("SELECT 1 FROM journal_meta WHERE key='legacy-import-v1'").fetchone():
            return
        try:
            events = json.loads((DATA / 'watchdog-notifications.json').read_text())
        except (OSError, ValueError):
            events = []
        pairs = {}
        for e in events:
            key = str(e.get('id', ''))
            if key.endswith('-outage') and key.split('-')[0].isdigit():
                pairs[key.split('-')[0]] = e
        for key, e in pairs.items():
            detected = float(e['created'])
            ident = 'historical-'+key
            reason = str(e.get('body', '历史异常通知'))[:450]
            create(c, detected, 'historical', 'historical_report', reason, {}, ident, 'historical_notification', 'notification-'+key)
            recovered = next((x for x in events if str(x.get('id')) == key+'-recovered'), None)
            if recovered:
                stamp = float(recovered['created'])
                c.execute("UPDATE incidents SET status='recovered',resolved_at=?,last_seen_at=? WHERE id=?", (stamp, stamp, ident))
            add_action(c, ident, detected, 'historical', 'detected', 'historical', '按历史 Bark 通知补录；发现/恢复时间使用通知生成时间，可能晚于实际发生时间', 'legacy-notify-'+key)
        try:
            lines = (DATA / 'watchdog-recoveries').read_text().splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                stamp, kind = line.split()
                stamp = int(stamp)
            except (ValueError, TypeError):
                continue
            row = c.execute("SELECT * FROM incidents WHERE quality='historical_notification' AND detected_at<=? AND (resolved_at IS NULL OR resolved_at>=?) ORDER BY detected_at DESC LIMIT 1", (stamp+5, stamp)).fetchone()
            ident = row['id'] if row else 'historical-action-'+str(stamp)+'-'+kind
            if not row:
                create(c, stamp, 'historical', 'historical_action', '仅有历史修复动作，异常起因、发生时间及恢复结果未记录', {}, ident, 'historical_action', 'legacy-'+str(stamp)+'-'+kind, detected=False)
            c.execute('UPDATE incidents SET repair_started_at=coalesce(repair_started_at,?) WHERE id=?', (stamp, ident))
            add_action(c, ident, stamp, 'historical', kind, 'requested', '历史动作记录；命令执行不等于修复成功', 'legacy-action-'+str(stamp)+'-'+kind)
        c.execute("INSERT INTO journal_meta(key,value) VALUES('legacy-import-v1',?)", (str(time.time()),))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('import-history')
    p = sub.add_parser('observe')
    p.add_argument('--device', default='quectel0')
    p.add_argument('health')
    p.add_argument('checks', type=int)
    for k in ('state', 'registration', 'signal', 'provider', 'voice', 'sms', 'active_channels', 'modem_calls', 'tasks', 'commands', 'usb_audio', 'usb_control'):
        p.add_argument(k, nargs='?', default='')
    p = sub.add_parser('action')
    p.add_argument('--device', default='quectel0')
    p.add_argument('action')
    p.add_argument('result')
    p.add_argument('message')
    args = vars(parser.parse_args())
    command = args.pop('command')
    device = args.pop('device', 'quectel0')
    if not re.fullmatch(r'quectel[0-9]', device):
        raise SystemExit(2)
    if command == 'import-history':
        import_history()
    elif command == 'observe':
        health, checks = args.pop('health'), args.pop('checks')
        for k in ('voice', 'sms', 'usb_audio', 'usb_control'):
            if args.get(k) in ('Yes', '1', 'true'):
                args[k] = True
            elif args.get(k) in ('No', '0', 'false'):
                args[k] = False
            else:
                args.pop(k, None)
        for k in ('active_channels', 'modem_calls', 'tasks', 'commands'):
            args[k] = int(args[k]) if args[k].isdigit() else None
        observe(health, checks, args, device=device)
    else:
        action(args['action'], args['message'], args['result'], device=device)
    print('EC20 journal updated')


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main()
    except Exception:
        print('EC20 journal update failed; inspect local database', file=__import__('sys').stderr)
        raise SystemExit(1)
