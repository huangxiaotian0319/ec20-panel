"""Call log, call notifications and the incoming-call blacklist.

Asterisk writes one CDR row per call leg to /var/log/asterisk/master.db (cdr_sqlite3_custom,
configured by server.py). Nothing here sits in the call path: this module only reads those
rows afterwards, groups the legs of a call (same linkedid) and pushes Bark notifications.
The blacklist lives in the Asterisk database; the dialplan checks it with DB_EXISTS.
"""
import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

DATA = Path('/var/lib/asterisk/db')
CDR_DB = Path('/var/log/asterisk/master.db')
FAMILY = 'ec20-blacklist'
CDR_COLUMNS = ('calldate', 'answered', 'ended', 'clid', 'src', 'dst', 'dcontext', 'channel', 'dstchannel', 'lastapp', 'lastdata',
               'duration', 'billsec', 'disposition', 'uniqueid', 'linkedid', 'userfield')
CDR_TIMES = {'calldate': 'start,u', 'answered': 'answer,u', 'ended': 'end,u'}  # epoch seconds
CDR_CONF = ('[master]\ntable => cdr\ncolumns => ' + ', '.join(CDR_COLUMNS) + '\nvalues => ' +
            ','.join("'${CDR(%s)}'" % CDR_TIMES.get(c, c) for c in CDR_COLUMNS) + '\n')
# Legs that used the mobile network: a call from the modem, or an extension dialling out through it.
MOBILE = "(channel LIKE 'Quectel/%' OR (channel LIKE 'PJSIP/%' AND (dstchannel LIKE 'Quectel/%' OR lastdata LIKE 'Quectel/%')))"
DEFAULTS = {'notify_missed': True, 'notify_incoming': False}
NUMBER = re.compile(r'\+?[0-9]{3,20}')
CLI = SMS = None
_lock = threading.Lock()
_seen_top = None


def configure(cli, sms):
    global CLI, SMS
    CLI, SMS = cli, sms


@contextmanager
def connect():
    c = sqlite3.connect(CDR_DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def enabled():
    if not CDR_DB.exists():
        return False
    try:
        with connect() as c:
            c.execute('SELECT AcctId FROM cdr LIMIT 1')
        return True
    except sqlite3.Error:
        return False


def recorded_devices():
    """Both connected legs and unsuccessful dial attempts can still refer to a removed modem."""
    if not CDR_DB.exists():
        return set()
    with connect() as c:
        return {row[0] for column in ('channel', 'dstchannel', 'lastdata') for row in c.execute(
            f"SELECT DISTINCT substr({column},9,8) FROM cdr WHERE {column} LIKE 'Quectel/quectel%'")}


def _state_path():
    return DATA / 'panel-calls.json'


def _state():
    try:
        value = json.loads(_state_path().read_text())
    except (OSError, ValueError):
        value = {}
    return {**DEFAULTS, **(value if isinstance(value, dict) else {})}


def _save_state(value):
    path = _state_path()
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value))
    tmp.chmod(0o600)
    tmp.replace(path)


def settings():
    value = _state()
    return {key: bool(value[key]) for key in DEFAULTS}


def save_settings(value):
    if not isinstance(value, dict) or not value or any(key not in DEFAULTS or not isinstance(flag, bool) for key, flag in value.items()):
        raise ValueError('请求参数不正确')
    with _lock:
        _save_state({**_state(), **value})
    return settings()


def _endpoint(channel):
    match = re.match(r'PJSIP/([^-]+)-', channel or '')
    return match[1] if match else None


def summarize(rows):
    """One call from its CDR legs (rows sharing a linkedid)."""
    rows = sorted(rows, key=lambda r: r['AcctId'])
    incoming = any(r['channel'].startswith('Quectel/') for r in rows)
    answered = [r for r in rows if r['disposition'] == 'ANSWERED']
    best = max(answered, key=lambda r: int(r['billsec'] or 0)) if answered else None
    first = rows[0]
    if incoming:
        status = 'blocked' if any(r['userfield'] == 'blocked' for r in rows) else 'answered' if best else 'missed'
        number, extension = first['src'], _endpoint(best['dstchannel']) if best else None
    else:
        dispositions = {r['disposition'] for r in rows}
        reached = any((r['dstchannel'] or '').startswith('Quectel/') for r in rows)  # the modem took the call
        status = 'answered' if best else 'failed' if not reached else 'busy' if 'BUSY' in dispositions else 'no_answer' if 'NO ANSWER' in dispositions else 'failed'
        number, extension = first['dst'], _endpoint(first['channel'])
    device = next((m[1] for m in (re.match(r'Quectel/(.+)-[^-]+$', r[k] or '') for r in rows for k in ('channel', 'dstchannel')) if m), None)
    return {
        'id': first['linkedid'], 'cursor': rows[-1]['AcctId'], 'direction': 'in' if incoming else 'out',
        'number': number or '', 'extension': extension, 'device': device, 'status': status,
        'started': float(first['calldate'] or 0), 'duration': int(best['billsec'] or 0) if best else 0,
        'ring': max(int(r['duration'] or 0) for r in rows) - (int(best['billsec'] or 0) if best else 0),
    }


def _groups(c, before=None, since=None, chunk=200):
    """Calls newest first, as lists of legs."""
    sql = 'SELECT linkedid, max(AcctId) AS last FROM cdr WHERE ' + MOBILE
    params = []
    if since is not None:
        sql += ' AND CAST(calldate AS REAL)>=?'
        params.append(since)
    sql += ' GROUP BY linkedid'
    while True:
        having, extra = (' HAVING last<?', [before]) if before is not None else ('', [])
        ids = c.execute(sql + having + ' ORDER BY last DESC LIMIT ?', params + extra + [chunk]).fetchall()
        if not ids:
            return
        marks = ','.join('?' * len(ids))
        legs = {}
        for row in c.execute('SELECT * FROM cdr WHERE ' + MOBILE + ' AND linkedid IN (' + marks + ')', [i['linkedid'] for i in ids]):
            legs.setdefault(row['linkedid'], []).append(row)
        for i in ids:
            yield legs[i['linkedid']]
        if len(ids) < chunk:
            return
        before = ids[-1]['last']


def query(limit=30, before=None, kind='all', now=None, device=None):
    """Calls, newest first. device limits the list (and the missed counter) to one modem."""
    if not 1 <= limit <= 200 or kind not in ('all', 'missed', 'in', 'out'):
        raise ValueError('请求参数不正确')
    mine = (lambda i: i['device'] == device) if device else (lambda i: True)
    result = {'enabled': enabled(), 'items': [], 'has_more': False, 'missed_week': 0, 'total': 0, 'settings': settings()}
    if not result['enabled']:
        return result
    now = time.time() if now is None else now
    wanted = {'all': lambda i: True, 'missed': lambda i: i['status'] == 'missed', 'in': lambda i: i['direction'] == 'in', 'out': lambda i: i['direction'] == 'out'}[kind]
    with connect() as c:
        for legs in _groups(c, before):
            item = summarize(legs)
            if wanted(item) and mine(item):
                if len(result['items']) == limit:
                    result['has_more'] = True
                    break
                result['items'].append(item)
        week = [summarize(legs) for legs in _groups(c, since=now - 7 * 86400)]
        result['missed_week'] = sum(i['status'] == 'missed' and mine(i) for i in week)
        if device:
            like = 'Quectel/' + device + '-%'
            result['total'] = c.execute('SELECT count(DISTINCT linkedid) FROM cdr WHERE ' + MOBILE + ' AND (channel LIKE ? OR dstchannel LIKE ?)', (like, like)).fetchone()[0]
        else:
            result['total'] = c.execute('SELECT count(DISTINCT linkedid) FROM cdr WHERE ' + MOBILE).fetchone()[0]
    return result


def _rewind(top):
    """SQLite hands the highest AcctId out again once its row is deleted. After a delete the
    notification cursor must not stay above the highest remaining row, or the next call would look old."""
    global _seen_top
    state = _state()
    if state.get('last_id', 0) > top:
        _save_state({**state, 'last_id': top})
    if _seen_top is not None:
        _seen_top = min(_seen_top, top)


def delete(ids):
    if not enabled():
        return {'deleted': 0}
    with _lock:
        with connect() as c:
            c.execute('PRAGMA secure_delete=ON')
            found = c.execute('SELECT count(DISTINCT linkedid) FROM cdr WHERE linkedid IN (' + ','.join('?' * len(ids)) + ')', ids).fetchone()[0]
            c.execute('DELETE FROM cdr WHERE linkedid IN (' + ','.join('?' * len(ids)) + ')', ids)
            top = c.execute('SELECT coalesce(max(AcctId),0) FROM cdr').fetchone()[0]
        _rewind(top)
    return {'deleted': found}


def variants(number):
    """Every way the network may present one number; mainland mobiles come with and without +86."""
    number = number.strip()
    if not NUMBER.fullmatch(number):
        raise ValueError('号码格式不正确：3–20 位数字，可带 + 号')
    core = number[3:] if number.startswith('+86') else number[4:] if number.startswith('0086') else number
    if re.fullmatch(r'861[3-9][0-9]{9}', core):
        core = core[2:]
    if re.fullmatch(r'1[3-9][0-9]{9}', core):
        return core, [core, '+86' + core, '86' + core, '0086' + core]
    return number, [number]


def blacklist():
    entries = {}
    for line in CLI('database show ' + FAMILY).splitlines():
        match = re.match(r'/' + FAMILY + r'/(\S+)\s*:\s*(\S*)', line.strip())
        if match:
            key = variants(match[1])[0] if NUMBER.fullmatch(match[1]) else match[1]
            added = int(match[2]) if match[2].isdigit() else 0
            entries[key] = min(entries.get(key, added), added)
    return {'numbers': [{'number': n, 'added': t} for n, t in sorted(entries.items(), key=lambda e: (-e[1], e[0]))]}


def block(number):
    key, forms = variants(number)
    stamp = str(int(time.time()))
    for form in forms:
        CLI('database put ' + FAMILY + ' ' + form + ' ' + stamp)
    return key


def unblock(number):
    key, forms = variants(number)
    for form in forms:
        CLI('database del ' + FAMILY + ' ' + form)
    return key


def notify(title, body):
    """Best effort, one attempt per enabled Bark target, never blocks the caller."""
    def send():
        for target in SMS._active_targets():
            try:
                SMS._post_bark(target['url'], title, body, group='EC20电话')
            except Exception:
                pass
    threading.Thread(target=send, daemon=True).start()


def _line(device):
    """' · 模组 2' when the gateway has more than one modem, so a notification tells which SIM was called."""
    try:
        import modems
        return ' · ' + modems.label(device) if device and modems.multiple() else ''
    except Exception:
        return ''


def handle_event(event):
    """AMI event hook: a new modem channel in Ring state is an incoming call."""
    if event.get('Event') == 'Newchannel' and event.get('Channel', '').startswith('Quectel/') and event.get('ChannelState') == '4':
        if settings()['notify_incoming']:
            device = re.match(r'Quectel/(.+)-[^-]+$', event['Channel'])
            notify('来电 · ' + (event.get('CallerIDNum') or '未知号码') + _line(device and device[1]), 'SIM 卡号码正在被呼叫，分机开始振铃。')
        return True
    return False


def process_new(top_ready=None):
    """Handle CDR rows written since the last run: missed-call notifications and housekeeping.

    Rows are taken one polling cycle after they first appear, so every leg of a call is present.
    """
    global _seen_top
    if not enabled():
        return 0
    with _lock:
        state = _state()
        with connect() as c:
            top = c.execute('SELECT coalesce(max(AcctId),0) FROM cdr').fetchone()[0]
            if 'last_id' not in state:  # first run: never notify about history
                _save_state({**state, 'last_id': top})
                _seen_top = top
                return 0
            ready, _seen_top = (top_ready if top_ready is not None else _seen_top), top
            if ready is None or ready <= state['last_id']:
                return 0
            legs = {}
            for row in c.execute('SELECT * FROM cdr WHERE ' + MOBILE + ' AND AcctId>? AND AcctId<=?', (state['last_id'], ready)):
                legs.setdefault(row['linkedid'], []).append(row)
            calls = [summarize(rows) for rows in legs.values()]
            # Legs that never touched the modem (SMS hand-off channels, echo tests) are not kept.
            c.execute('DELETE FROM cdr WHERE AcctId<=? AND NOT ' + MOBILE, (ready,))
            top = c.execute('SELECT coalesce(max(AcctId),0) FROM cdr').fetchone()[0]
        _save_state({**state, 'last_id': ready})
        _rewind(top)
    if state['notify_missed']:
        for call in calls:
            if call['status'] == 'missed':
                when = time.strftime('%m-%d %H:%M', time.localtime(call['started'] + _tz_shift()))
                notify('未接来电 · ' + (call['number'] or '未知号码') + _line(call['device']), '来电时间 ' + when + '，响铃 ' + str(call['ring']) + ' 秒，无人接听。')
    return len(calls)


def _tz_shift():
    """Notifications use Beijing time, like the rest of the panel; the container clock is UTC."""
    return 8 * 3600 - (time.localtime().tm_gmtoff or 0)


def start():
    def poll():
        while True:
            try:
                process_new()
            except Exception:
                pass
            time.sleep(5)

    def listen():
        while True:
            link = None
            try:
                link = SMS.AMI(True)
                link.sock.settimeout(None)
                while True:
                    handle_event(link.read())
            except Exception:
                time.sleep(5)
            finally:
                if link:
                    link.close()

    threading.Thread(target=poll, daemon=True).start()
    threading.Thread(target=listen, daemon=True).start()
