"""HTTP API for the EC20 panel: session login, CSRF, login throttling, structured views.

Telephony, SMS and repair logic stays in server.py, sms.py, diagnostics.py and
eventlog.py. This module only exposes it to the web UI served by nginx.
"""
import csv
import hashlib
import io
import ipaddress
import json
import math
import os
import platform
import re
import secrets
import threading
import time
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

VERSION = '2.4.1'
DEV = os.environ.get('EC20_PANEL_DEV') == '1'
SIP = {
    'public_host': os.environ.get('EC20_PUBLIC_HOST', ''),
    'lan_host': os.environ.get('EC20_LAN_HOST', ''),
    'port': 5060, 'transport': 'UDP', 'echo': '600', 'rtp': '10000-10019',
}
TZ_OFFSET = 8 * 3600  # Day boundaries follow Beijing time, like the CSV export.
RAW_COMMANDS = {
    'device': 'quectel show device state {device}',
    'devices': 'quectel show devices',
    'endpoints': 'pjsip show endpoints',
    'contacts': 'pjsip show contacts',
    'channels': 'core show channels',
}
ENDPOINT_STATES = {'Unavailable': '离线', 'Not in use': '在线 · 空闲', 'In use': '通话中', 'Busy': '忙线', 'Ringing': '振铃中',
                   'Ring in use': '通话中 · 振铃', 'On Hold': '保持中', 'Invalid': '未知', 'Unknown': '未知'}
CHANNEL_STATES = {'Down': '空闲', 'Rsrvd': '已预留', 'OffHook': '摘机', 'Dialing': '拨号中', 'Ring': '呼叫中', 'Ringing': '振铃中',
                  'Up': '通话中', 'Busy': '忙线', 'Dialing Offhook': '拨号中', 'Pre-ring': '即将振铃'}
MESSAGE_KEYS = ('id', 'direction', 'number', 'body', 'created', 'status', 'detail', 'bark_status', 'device')


class _Context:
    cli = load = persist = lock = auth = change_password = sms = diagnostics = eventlog = None
    modem = calls = metrics = esim = modems = apply_modems = None


CTX = _Context()


def configure(**values):
    for key, value in values.items():
        if not hasattr(_Context, key):
            raise TypeError(key)
        setattr(CTX, key, value)


class Sessions:
    """In-memory login sessions. Only a hash of each cookie token is kept."""
    IDLE = {False: 12 * 3600, True: 7 * 86400}
    LIFETIME = {False: 7 * 86400, True: 30 * 86400}
    LIMIT = 16

    def __init__(self):
        self._lock = threading.Lock()
        self._items = {}

    @staticmethod
    def _key(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def _alive(self, session, now):
        remember = session['remember']
        return now - session['seen'] < self.IDLE[remember] and now - session['created'] < self.LIFETIME[remember]

    def create(self, remember=False, now=None):
        now = time.time() if now is None else now
        token = secrets.token_urlsafe(32)
        session = {'csrf': secrets.token_urlsafe(32), 'created': now, 'seen': now, 'remember': bool(remember)}
        with self._lock:
            for key in [k for k, s in self._items.items() if not self._alive(s, now)]:
                del self._items[key]
            while len(self._items) >= self.LIMIT:
                del self._items[min(self._items, key=lambda k: self._items[k]['seen'])]
            self._items[self._key(token)] = session
        return token, dict(session)

    def get(self, token, now=None):
        if not token:
            return None
        now = time.time() if now is None else now
        with self._lock:
            key = self._key(token)
            session = self._items.get(key)
            if not session:
                return None
            if not self._alive(session, now):
                del self._items[key]
                return None
            session['seen'] = now
            return dict(session)

    def drop(self, token):
        with self._lock:
            self._items.pop(self._key(token), None)

    def clear(self):
        with self._lock:
            self._items.clear()


class Throttle:
    """Failed-login limiter keyed by IPv4 address or IPv6 /64.

    A key is locked after LIMIT failures inside WINDOW. While failures from all
    keys reach GLOBAL_LIMIT, a key with any recent failure must wait, so address
    rotation gets one guess per key and clients without failures are unaffected.
    """
    WINDOW = 600
    LIMIT = 5
    LOCKOUT = 600
    GLOBAL_LIMIT = 50
    MAX_KEYS = 4096

    def __init__(self):
        self._lock = threading.Lock()
        self._fails = {}
        self._locked = {}

    @staticmethod
    def key(address):
        try:
            ip = ipaddress.ip_address(str(address).strip())
        except ValueError:
            return 'unknown'
        if ip.version == 6:
            if ip.ipv4_mapped:
                return str(ip.ipv4_mapped)
            return str(ipaddress.ip_network((ip, 64), strict=False))
        return str(ip)

    def _prune(self, now):
        for key in list(self._fails):
            recent = [t for t in self._fails[key] if now - t < self.WINDOW]
            if recent:
                self._fails[key] = recent
            else:
                del self._fails[key]
        for key in [k for k, until in self._locked.items() if until <= now]:
            del self._locked[key]

    def wait(self, key, now=None):
        """Seconds before this key may try again; 0 when allowed now."""
        now = time.time() if now is None else now
        with self._lock:
            self._prune(now)
            until = self._locked.get(key, 0)
            if until > now:
                return int(until - now) + 1
            mine = self._fails.get(key)
            if mine and sum(len(v) for v in self._fails.values()) >= self.GLOBAL_LIMIT:
                return int(mine[0] + self.WINDOW - now) + 1
            return 0

    def fail(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            self._prune(now)
            if key not in self._fails and len(self._fails) >= self.MAX_KEYS:
                del self._fails[min(self._fails, key=lambda k: self._fails[k][-1])]
            self._fails.setdefault(key, []).append(now)
            if len(self._fails[key]) >= self.LIMIT:
                self._locked[key] = now + self.LOCKOUT

    def reset(self, key):
        with self._lock:
            self._fails.pop(key, None)
            self._locked.pop(key, None)


class Cache:
    def __init__(self):
        self._lock = threading.Lock()
        self._items = {}

    def get(self, key, ttl, produce):
        with self._lock:
            hit = self._items.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
        value = produce()
        with self._lock:
            self._items[key] = (time.monotonic(), value)
        return value

    def clear(self):
        with self._lock:
            self._items.clear()


SESSIONS = Sessions()
THROTTLE = Throttle()
CACHE = Cache()


def cookie_name():
    return 'ec20_session' if DEV else '__Host-ec20_session'


def cookie(token, remember=False, clear=False):
    parts = [cookie_name() + '=' + token, 'Path=/', 'HttpOnly', 'SameSite=Strict']
    if not DEV:
        parts.append('Secure')
    if clear:
        parts.append('Max-Age=0')
    elif remember:
        parts.append('Max-Age=' + str(Sessions.LIFETIME[True]))
    return '; '.join(parts)


def fields(text):
    return {k.strip(): v.strip() for line in text.splitlines() if ':' in line for k, v in [line.split(':', 1)]}


def _int(value):
    return int(value) if isinstance(value, str) and value.isdigit() else None


def _known(value):
    return value if value and value.lower() != 'unknown' else None


def parse_signal(value):
    """chan_quectel prints 'RSSI, dBm', e.g. '25, -63 dBm'; 99 means unknown."""
    match = re.match(r'\s*(\d+)\s*(?:,\s*(?:[<>]=\s*)?(-?\d+)\s*dBm)?', value or '')
    rssi = int(match[1]) if match else None
    if rssi is None or not 0 <= rssi <= 31:
        return {'rssi': None, 'dbm': None, 'level': 0}
    dbm = int(match[2]) if match[2] else 2 * rssi - 113
    level = 4 if rssi >= 20 else 3 if rssi >= 14 else 2 if rssi >= 8 else 1 if rssi >= 2 else 0
    return {'rssi': rssi, 'dbm': dbm, 'level': level}


def parse_device(text):
    f = fields(text)
    if 'State' not in f:
        raise RuntimeError('device state unavailable')
    registration = f.get('GSM Registration Status', 'Unknown')
    calls = {name.lower(): _int(f.get(name)) for name in ('Active', 'Held', 'Dialing', 'Alerting', 'Incoming', 'Waiting', 'Releasing', 'Initializing')}
    return {
        'name': f.get('Device', 'quectel0'), 'state': f['State'],
        'manufacturer': _known(f.get('Manufacturer')), 'model': _known(f.get('Model')), 'firmware': _known(f.get('Firmware')),
        'imei': _known(f.get('IMEI')), 'imsi': _known(f.get('IMSI')),
        'registration': registration, 'registered': registration.startswith('Registered'), 'roaming': 'roaming' in registration.lower(),
        'signal': parse_signal(f.get('RSSI')), 'provider': _known(f.get('Provider Name')),
        'lac': _known(f.get('Location area code')), 'cell_id': _known(f.get('Cell ID')),
        'subscriber_number': _known(f.get('Subscriber Number')), 'smsc': _known(f.get('SMS Service Center')),
        'voice': f.get('Voice') == 'Yes', 'sms': f.get('SMS') == 'Yes',
        'tasks': _int(f.get('Tasks in queue')), 'commands': _int(f.get('Commands in queue')),
        'calls': {'total': _int(f.get('Calls/Channels')), **calls},
        'audio_port': _known(f.get('Audio')), 'data_port': _known(f.get('Data')),
    }


ENDPOINT_LINE = re.compile(r'^\s*Endpoint:\s+(\S+)\s+(.+?)\s+(\d+) of (\S+)\s*$')
CONTACT_LINE = re.compile(r'^\s*Contact:\s+(\S+?)/(sips?:\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$')


def parse_endpoints(text):
    """Parse 'pjsip show endpoints' into {number: {state, channels, contacts}}."""
    result, current = {}, None
    for line in text.splitlines():
        match = ENDPOINT_LINE.match(line)
        if match:
            current = {'state': match[2].strip(), 'channels': int(match[3]), 'contacts': []}
            result[match[1].split('/')[0]] = current
            continue
        match = CONTACT_LINE.match(line)
        if match and current is not None:
            try:
                rtt = float(match[5])
                rtt = round(rtt, 1) if rtt == rtt else None  # 'nan' when not qualified
            except ValueError:
                rtt = None
            host = re.match(r'sips?:(?:[^@]*@)?([^;>]+)', match[2])
            current['contacts'].append({'uri': match[2], 'address': host[1] if host else '', 'status': match[4], 'rtt_ms': rtt})
    return result


def parse_channels(text):
    """Parse 'core show channels concise' ('!'-separated, 14 fields per channel)."""
    calls = []
    for line in text.splitlines():
        parts = line.split('!')
        if len(parts) < 14:
            continue
        head, tail = parts[:6], parts[-7:]
        name = head[0]
        extension = re.match(r'PJSIP/(\d+)-', name)
        modem = re.match(r'Quectel/(.+)-[^-]+$', name)
        calls.append({
            'channel': name, 'kind': 'sip' if name.startswith('PJSIP/') else 'mobile' if name.startswith('Quectel/') else 'other',
            'extension': extension[1] if extension else None, 'device': modem[1] if modem else None, 'context': head[1], 'exten': head[2],
            'state': head[4], 'state_label': CHANNEL_STATES.get(head[4], head[4]), 'application': head[5],
            'data': '!'.join(parts[6:-7]), 'caller_id': tail[0], 'duration_seconds': _int(tail[4]),
            'bridge_id': tail[5], 'unique_id': tail[6],
        })
    return calls


def canon(number):
    """Conversation key: mainland numbers with and without the +86 prefix are one contact."""
    n = number.strip()
    if n.startswith('+86') and len(n) > 3:
        return n[3:]
    if n.startswith('0086') and len(n) > 4:
        return n[4:]
    if re.fullmatch(r'861[3-9][0-9]{9}', n):
        return n[2:]
    return n


def view_device(device=None):
    device = device or CTX.modems.default_id()
    value = dict(CACHE.get('device:' + device, 3, lambda: parse_device(CTX.cli(RAW_COMMANDS['device'].format(device=device)))))
    value['checked_at'] = time.time()
    return value


def view_modems():
    """Configured modems with their live state, and modems that are plugged in but not configured."""
    value = CTX.modems.view()
    for modem in value['modems']:
        modem['live'] = None
        if modem['enabled']:
            try:
                d = view_device(modem['id'])
                modem['live'] = {k: d[k] for k in ('state', 'registration', 'registered', 'provider', 'signal', 'voice', 'sms', 'model', 'subscriber_number')}
                modem['live']['ready'] = d['state'] == 'Free' and d['voice'] and d['sms']
            except Exception:
                pass
    value['checked_at'] = time.time()
    return value


def reserved_modem_ids(extensions):
    """Old installations may still have line assignments for modems no longer configured."""
    used = {e.get('line') for e in extensions}
    with CTX.sms.connect() as c:
        used.update(r[0] for r in c.execute('SELECT DISTINCT device FROM messages'))
    with CTX.eventlog.connect() as c:
        used.update(r[0] for r in c.execute('SELECT DISTINCT device FROM incidents'))
    with CTX.metrics.connect() as c:
        used.update(r[0] for r in c.execute('SELECT DISTINCT device FROM samples'))
    used.update(CTX.calls.recorded_devices())
    for n in range(10):
        device = 'quectel%d' % n
        if CTX.diagnostics.recoveries_path(device).is_file():
            used.add(device)
    return used


def view_extensions():
    with CTX.lock:
        items = CTX.load()
    endpoints = CACHE.get('endpoints', 3, lambda: parse_endpoints(CTX.cli('pjsip show endpoints')))
    calls = CACHE.get('channels', 3, lambda: parse_channels(CTX.cli('core show channels concise')))
    rows = []
    listed = CTX.modems.load()
    active = CTX.modems.ids(listed)
    default = CTX.modems.default_id(listed)
    for item in items:
        endpoint = endpoints.get(item['number'], {'state': 'Unknown', 'channels': 0, 'contacts': []})
        state = endpoint['state']
        # the modem this extension dials out through; a choice that points at a removed or disabled modem falls back to the default
        line = item.get('line') if item.get('line') in active else default
        rows.append({'number': item['number'], 'name': item['name'], 'state': state, 'state_label': ENDPOINT_STATES.get(state, state),
                     'online': bool(endpoint['contacts']) or state not in ('Unavailable', 'Unknown', 'Invalid'),
                     'channels': endpoint['channels'], 'contacts': endpoint['contacts'],
                     'line': line, 'line_label': CTX.modems.label(line, listed), 'line_chosen': item.get('line') in active})
    lines = [{'id': m['id'], 'label': CTX.modems.label(m, listed), 'default': m['id'] == default} for m in listed if m['enabled']]
    calls = [{**c, 'device_label': CTX.modems.label(c['device'], listed) if c['device'] else None} for c in calls]
    return {'extensions': rows, 'calls': calls, 'sip': SIP, 'lines': lines, 'checked_at': time.time()}


def view_secret(number):
    with CTX.lock:
        item = next((e for e in CTX.load() if e['number'] == number), None)
    return item


def view_system():
    def version():
        match = re.match(r'Asterisk (\S+)', CTX.cli('core show version'))
        return match[1] if match else None

    def uptime():
        text = CTX.cli('core show uptime seconds')
        up, reload = re.search(r'System uptime:\s*(\d+)', text), re.search(r'Last reload:\s*(\d+)', text)
        return {'uptime_seconds': int(up[1]) if up else None, 'reload_seconds': int(reload[1]) if reload else None}

    value = {'panel_version': VERSION, 'python_version': platform.python_version(), 'server_time': time.time(), 'sip': SIP,
             'asterisk_version': None, 'uptime_seconds': None, 'reload_seconds': None}
    try:
        value['asterisk_version'] = CACHE.get('version', 300, version)
        value.update(CACHE.get('uptime', 10, uptime))
    except Exception:
        pass
    return value


def _labels():
    listed = CTX.modems.load()
    return {m['id']: CTX.modems.label(m, listed) for m in listed}


def sms_threads(limit=200, now=None, device=None):
    """Conversations, newest first: one per modem and peer number. device limits the list to one modem."""
    now = time.time() if now is None else now
    where, params = (' WHERE device=?', [device]) if device else ('', [])
    with CTX.sms.connect() as c:
        rows = c.execute(
            "SELECT * FROM (SELECT *, rowid AS cursor, row_number() OVER (PARTITION BY device, number ORDER BY created DESC, rowid DESC) AS rn,"
            " count(*) OVER (PARTITION BY device, number) AS n, sum(direction='in') OVER (PARTITION BY device, number) AS n_in"
            " FROM messages" + where + ") WHERE rn=1 ORDER BY created DESC, cursor DESC", params).fetchall()
        recent = {r[0]: r[1] for r in c.execute('SELECT direction,count(*) FROM messages' + (where + ' AND' if where else ' WHERE') + ' created>? GROUP BY direction', params + [now - 86400])}
        total = c.execute('SELECT count(*) FROM messages' + where, params).fetchone()[0]
    threads, labels = {}, _labels()
    active = set(CTX.modems.ids())
    for row in rows:
        key = canon(row['number'])
        thread = threads.setdefault((row['device'], key), {'number': key, 'device': row['device'], 'device_label': labels.get(row['device'], row['device']),
                                                           'device_active': row['device'] in active, 'count': 0, 'in_count': 0, 'last': None})
        thread['count'] += row['n']
        thread['in_count'] += row['n_in']
        if thread['last'] is None:
            thread['last'] = {k: row[k] for k in MESSAGE_KEYS}
    ordered = list(threads.values())[:limit]
    for thread in ordered:
        thread['out_count'] = thread['count'] - thread['in_count']
        thread['reply_to'] = thread['last']['number']
    return {'threads': ordered, 'thread_total': len(threads), 'total': total, 'recent': {'in': recent.get('in', 0), 'out': recent.get('out', 0)}, 'health': CTX.sms.health()}


def _numbers(c, key, device):
    """The stored forms of a canonical number, within one modem when device is given."""
    sql, params = ('SELECT DISTINCT number FROM messages WHERE device=?', [device]) if device else ('SELECT DISTINCT number FROM messages', [])
    return [r[0] for r in c.execute(sql, params) if canon(r[0]) == key]


def sms_messages(key, before=None, limit=50, device=None, before_cursor=None):
    if not 1 <= limit <= 200 or (before is not None and not math.isfinite(before)):
        raise ValueError('请求参数不正确')
    if before_cursor is not None and (before is None or not 0 < before_cursor < 2**63):
        raise ValueError('请求参数不正确')
    with CTX.sms.connect() as c:
        numbers = _numbers(c, key, device)
        rows = []
        if numbers:
            sql = 'SELECT rowid AS cursor,' + ','.join(MESSAGE_KEYS) + ' FROM messages WHERE number IN (' + ','.join('?' * len(numbers)) + ')'
            params = list(numbers)
            if device:
                sql += ' AND device=?'
                params.append(device)
            if before_cursor is not None:
                sql += ' AND (created,rowid)<(?,?)'
                params.extend((before, before_cursor))
            elif before is not None:
                sql += ' AND created<?'
                params.append(before)
            rows = [dict(r) for r in c.execute(sql + ' ORDER BY created DESC, rowid DESC LIMIT ?', params + [limit + 1])]
    labels = _labels()
    for row in rows:
        row['device_label'] = labels.get(row['device'], row['device'])
        row['code'] = CTX.sms.extract_code(row['body']) if row['direction'] == 'in' else None
    return {'number': key, 'device': device, 'messages': rows[:limit][::-1], 'has_more': len(rows) > limit}


def _cell(value):
    """Spreadsheets run cells that start with = + - @ as formulas; keep message text inert."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def sms_csv(device=None):
    out = io.StringIO()
    writer = csv.writer(out)
    # the modem column appears once the gateway has, or had, more than one modem
    labels = _labels()
    with CTX.sms.connect() as c:
        several = len(labels) > 1 or c.execute('SELECT count(DISTINCT device) FROM messages').fetchone()[0] > 1
        writer.writerow(['时间（北京时间）', '方向', '号码', '内容', '状态', '说明'] + (['模组'] if several else []))
        where, params = (' WHERE device=?', [device]) if device else ('', [])
        for r in c.execute('SELECT created,direction,number,body,status,detail,device FROM messages' + where + ' ORDER BY created, rowid', params):
            when = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(r['created'] + TZ_OFFSET))
            writer.writerow([when, '收到' if r['direction'] == 'in' else '发出', _cell(r['number']), _cell(r['body']), r['status'], _cell(r['detail'])]
                            + ([_cell(labels.get(r['device'], r['device']))] if several else []))
    return '\ufeff' + out.getvalue()


def sms_delete(ids=None, key=None, through=None, device=None):
    with CTX.sms.connect() as c:
        c.execute('PRAGMA secure_delete=ON')
        if ids is not None:
            where, params = 'id IN (' + ','.join('?' * len(ids)) + ')', list(ids)
        else:
            numbers = _numbers(c, key, device)
            if not numbers:
                return {'deleted': 0, 'skipped': 0}
            where, params = 'number IN (' + ','.join('?' * len(numbers)) + ') AND created<=?', numbers + [through]
            if device:
                where += ' AND device=?'
                params.append(device)
        skipped = c.execute('SELECT count(*) FROM messages WHERE ' + where + " AND status='sending'", params).fetchone()[0]
        where += " AND status<>'sending'"
        for table in ('bark_deliveries', 'bark_batches'):
            c.execute('DELETE FROM ' + table + ' WHERE message_id IN (SELECT id FROM messages WHERE ' + where + ')', params)
        deleted = c.execute('DELETE FROM messages WHERE ' + where, params).rowcount
    return {'deleted': deleted, 'skipped': skipped}


def compute_availability(intervals, since, now, days=14):
    """Per-day share of time without a recorded incident.

    intervals: (start, end) of observed incidents. since: when the journal began;
    earlier time counts as no data. Days are Beijing-time calendar days.
    """
    merged = []
    for start, end in sorted((max(a, since), min(b, now)) for a, b in intervals if since is not None):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    today = (int(now) + TZ_OFFSET) // 86400 * 86400 - TZ_OFFSET
    result, covered_total, down_total = [], 0.0, 0.0
    for index in range(days - 1, -1, -1):
        begin = today - index * 86400
        low, high = (max(begin, since) if since is not None else None), min(begin + 86400, now)
        day = {'date': time.strftime('%Y-%m-%d', time.gmtime(begin + TZ_OFFSET)), 'covered_seconds': 0, 'downtime_seconds': 0,
               'incidents': sum(begin <= a < begin + 86400 for a, _ in intervals), 'ratio': None}
        if low is not None and high > low:
            down = sum(max(0.0, min(b, high) - max(a, low)) for a, b in merged)
            covered = high - low
            day.update(covered_seconds=round(covered), downtime_seconds=round(down), ratio=round(1 - down / covered, 5))
            covered_total += covered
            down_total += down
        result.append(day)
    return {'days': result, 'ratio': round(1 - down_total / covered_total, 5) if covered_total else None,
            'covered_seconds': round(covered_total), 'downtime_seconds': round(down_total), 'since': since, 'checked_at': now}


def availability(days=14, now=None, device=None):
    """Share of time without a recorded incident: of one modem, or (without device) of the gateway as a whole."""
    if not 1 <= days <= 90:
        raise ValueError('请求参数不正确')
    now = time.time() if now is None else now
    with CTX.eventlog.connect() as c:
        rows = c.execute("SELECT detected_at,resolved_at,last_seen_at,status FROM incidents WHERE quality='observed' AND detected_at IS NOT NULL"
                         + (' AND device=?' if device else ''), [device] if device else []).fetchall()
        meta = c.execute("SELECT value FROM journal_meta WHERE key='legacy-import-v1'").fetchone()
    intervals = [(r['detected_at'], now if r['status'] in CTX.eventlog.OPEN else (r['resolved_at'] or r['last_seen_at'])) for r in rows]
    starts = [a for a, _ in intervals]
    try:
        starts.append(float(meta[0]))
    except (TypeError, ValueError):
        pass
    return compute_availability(intervals, min(starts) if starts else None, now, days)


def _number(query, name, default, kind=int):
    try:
        return kind(query[name][0]) if name in query else default
    except ValueError:
        raise ValueError('请求参数不正确') from None


class Handler(BaseHTTPRequestHandler):
    server_version = 'EC20Panel'
    sys_version = ''

    def log_message(self, *_):
        pass

    def reply(self, code, body, content_type='application/json; charset=utf-8', headers=()):
        payload = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, code, value, headers=()):
        self.reply(code, json.dumps(value, ensure_ascii=False), headers=headers)

    def fail(self, code, message):
        self.send_json(code, {'error': message})

    def token(self):
        for part in self.headers.get('Cookie', '').split(';'):
            name, _, value = part.strip().partition('=')
            if name == cookie_name():
                return value
        return ''

    def identity(self, session):
        with CTX.lock:
            username = CTX.auth['username']
        return {'authenticated': True, 'username': username, 'csrf': session['csrf'], 'version': VERSION}

    def client_key(self):
        peer = self.client_address[0]
        forwarded = self.headers.get('X-Real-IP')
        try:
            trusted = ipaddress.ip_address(peer).is_loopback
        except ValueError:
            trusted = False
        return THROTTLE.key(forwarded if forwarded and trusted else peer)

    def same_origin(self):
        site = self.headers.get('Sec-Fetch-Site')
        if site and site not in ('same-origin', 'none'):
            return False
        origin = self.headers.get('Origin')
        if origin:
            expected = self.headers.get('X-Forwarded-Host') or self.headers.get('Host', '')
            return urlsplit(origin).netloc.lower() == expected.lower()
        return True

    GET = {
        '/api/diagnostics': ('get_diagnostics', '状态读取失败，请稍后重试'),
        '/api/device': ('get_device', '设备状态读取失败，请稍后重试'),
        '/api/modems': ('get_modems', '模组列表读取失败，请稍后重试'),
        '/api/raw': ('get_raw', 'Asterisk 暂未就绪，请稍后刷新'),
        '/api/system': ('get_system', '系统信息读取失败，请稍后重试'),
        '/api/extensions': ('get_extensions', 'Asterisk 暂未就绪，请稍后刷新'),
        '/api/extensions/secret': ('get_secret', '分机信息读取失败，请稍后重试'),
        '/api/sms/threads': ('get_threads', '短信读取失败，请稍后重试'),
        '/api/sms/messages': ('get_messages', '短信读取失败，请稍后重试'),
        '/api/sms/export.csv': ('get_sms_csv', '短信导出失败，请稍后重试'),
        '/api/calls': ('get_calls', '通话记录读取失败，请稍后重试'),
        '/api/blacklist': ('get_blacklist', '黑名单读取失败，请稍后重试'),
        '/api/cellular': ('get_cellular', '蜂窝网络信息读取失败，请稍后重试'),
        '/api/network': ('get_network', '网络设置读取失败，请稍后重试'),
        '/api/signal': ('get_signal', '信号历史读取失败，请稍后重试'),
        '/api/esim': ('get_esim', 'eSIM 信息读取失败，请稍后重试'),
        '/api/bark': ('get_bark', 'Bark 配置读取失败，请稍后重试'),
        '/api/incidents': ('get_incidents', '异常日志读取失败'),
        '/api/incidents.csv': ('get_incidents_csv', '异常日志读取失败'),
        '/api/availability': ('get_availability', '可用率读取失败，请稍后重试'),
    }
    POST = {
        '/api/logout': 'post_logout',
        '/api/repair': 'post_repair',
        '/api/modem/reboot': 'post_repair',
        '/api/modems/add': 'post_modems',
        '/api/modems/update': 'post_modems',
        '/api/modems/delete': 'post_modems',
        '/api/bark': 'post_bark',
        '/api/password': 'post_password',
        '/api/sms/send': 'post_sms_send',
        '/api/sms/delete': 'post_sms_delete',
        '/api/sms/bark-test': 'post_bark_test',
        '/api/calls/settings': 'post_calls_settings',
        '/api/calls/delete': 'post_calls_delete',
        '/api/blacklist/add': 'post_blacklist',
        '/api/blacklist/delete': 'post_blacklist',
        '/api/network/scan': 'post_network',
        '/api/network/select': 'post_network',
        '/api/network/data': 'post_network',
        '/api/modem/at': 'post_at',
        '/api/esim/profile': 'post_esim',
        '/api/esim/download': 'post_esim',
        '/api/esim/notifications': 'post_esim',
        '/api/extensions/save': 'post_extension',
        '/api/extensions/delete': 'post_extension',
    }

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == '/api/session':
            session = SESSIONS.get(self.token())
            self.send_json(200, self.identity(session) if session else {'authenticated': False, 'version': VERSION})
            return
        route = self.GET.get(url.path)
        if not route:
            self.fail(404, '接口不存在')
            return
        if not SESSIONS.get(self.token()):
            self.fail(401, '未登录或登录已过期')
            return
        try:
            getattr(self, route[0])(parse_qs(url.query))
        except CTX.diagnostics.RepairConflict as e:
            self.fail(409, str(e))
        except ValueError as e:
            self.fail(400, str(e))
        except Exception:
            self.fail(503, route[1])

    @staticmethod
    def device(source, required=True):
        """The modem a request is about: ?device= or {"device": ...}. Without one, the default modem (or every modem when not required)."""
        value = source.get('device')
        if isinstance(value, list):
            value = value[0]
        if value in (None, '') and not required:
            return None
        return CTX.modems.resolve(value)

    def get_diagnostics(self, query):
        self.send_json(200, CTX.diagnostics.status(device=self.device(query)))

    def get_device(self, query):
        self.send_json(200, view_device(self.device(query)))

    def get_modems(self, _):
        self.send_json(200, view_modems())

    def get_raw(self, query):
        name = query.get('name', ['device'])[0]
        if name not in RAW_COMMANDS:
            raise ValueError('请求参数不正确')
        command = RAW_COMMANDS[name].format(device=self.device(query))
        self.send_json(200, {'name': name, 'command': command, 'output': CTX.cli(command), 'checked_at': time.time()})

    def get_system(self, _):
        self.send_json(200, view_system())

    def get_extensions(self, _):
        self.send_json(200, view_extensions())

    def get_secret(self, query):
        item = view_secret(query.get('number', [''])[0])
        if item:
            self.send_json(200, item)
        else:
            self.fail(404, '分机不存在')

    def get_threads(self, query):
        self.send_json(200, sms_threads(max(1, min(2000, _number(query, 'limit', 200))), device=self._history_device(query)))

    def get_messages(self, query):
        key = query.get('number', [''])[0]
        if not key or len(key) > 64:
            raise ValueError('请求参数不正确')
        self.send_json(200, sms_messages(canon(key), _number(query, 'before', None, float), _number(query, 'limit', 50),
                                         self._history_device(query), _number(query, 'before_cursor', None)))

    @staticmethod
    def _history_device(source):
        """Optional modem filter for stored SMS and calls. Unlike live requests it may name a modem that was removed."""
        value = source.get('device')
        if isinstance(value, list):
            value = value[0]
        if value in (None, ''):
            return None
        if not isinstance(value, str) or not re.fullmatch(r'quectel[0-9]', value):
            raise ValueError('请求参数不正确')
        return value

    def get_sms_csv(self, query):
        self.reply(200, sms_csv(self._history_device(query)), 'text/csv; charset=utf-8', [('Content-Disposition', 'attachment; filename="ec20-sms.csv"')])

    def get_calls(self, query):
        result = CTX.calls.query(_number(query, 'limit', 30), _number(query, 'before', None), query.get('kind', ['all'])[0], device=self._history_device(query))
        labels = _labels()
        for item in result['items']:
            item['device_label'] = labels.get(item['device'], item['device']) if item['device'] else None
        self.send_json(200, result)

    def get_blacklist(self, _):
        self.send_json(200, CTX.calls.blacklist())

    def get_cellular(self, query):
        self.send_json(200, CTX.modem.cellular(fresh=query.get('fresh', ['0'])[0] == '1', device=self.device(query)))

    def get_network(self, query):
        self.send_json(200, CTX.modem.network(fresh=query.get('fresh', ['0'])[0] == '1', device=self.device(query)))

    def get_signal(self, query):
        self.send_json(200, CTX.metrics.series(_number(query, 'hours', 24), device=self.device(query)))

    def get_esim(self, query):
        # lpac opens the spare port itself; exclude the watchdog and network jobs while it runs.
        with CTX.diagnostics.repair_lock(shared=True):
            result = CTX.esim.status(fresh=query.get('fresh', ['0'])[0] == '1', device=self.device(query))
        self.send_json(200, result)

    def get_bark(self, _):
        self.send_json(200, CTX.sms.bark_settings())

    def get_incidents(self, query):
        result = CTX.eventlog.query(_number(query, 'limit', 20), _number(query, 'offset', 0),
                                    query.get('status', ['all'])[0], query.get('source', ['all'])[0], self._history_device(query))
        labels = _labels()
        for item in result['items']:
            item['device_label'] = labels.get(item['device'], item['device'])
        self.send_json(200, result)

    def get_incidents_csv(self, query):
        body = CTX.eventlog.csv_export(query.get('status', ['all'])[0], query.get('source', ['all'])[0], self._history_device(query), _labels())
        self.reply(200, body, 'text/csv; charset=utf-8', [('Content-Disposition', 'attachment; filename="ec20-incidents.csv"')])

    def get_availability(self, query):
        self.send_json(200, availability(_number(query, 'days', 14), device=self._history_device(query)))

    def do_POST(self):
        path = urlsplit(self.path).path
        login = path == '/api/login'
        if not login and path not in self.POST:
            self.fail(404, '接口不存在')
            return
        if not self.same_origin():
            self.fail(403, '请求来源不被允许')
            return
        token, session = self.token(), None
        if not login:
            session = SESSIONS.get(token)
            if not session:
                self.fail(401, '未登录或登录已过期')
                return
            if not secrets.compare_digest(self.headers.get('X-CSRF-Token', '').encode(), session['csrf'].encode()):
                self.fail(403, '请刷新页面后重试')
                return
        try:
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size < 8192 or not self.headers.get('Content-Type', '').lower().startswith('application/json'):
                    raise ValueError()
                value = json.loads(self.rfile.read(size))
            except ValueError:
                raise ValueError('请求格式不正确') from None
            if not isinstance(value, dict):
                raise ValueError('请求格式不正确')
            # Only omission means "default" (or "all" for conversation deletion). JSON is not a query list.
            if 'device' in value and (not isinstance(value['device'], str) or not value['device']):
                raise ValueError('模组编号不正确')
            if login:
                self.post_login(value)
            else:
                getattr(self, self.POST[path])(value, path, token)
        except CTX.diagnostics.RepairConflict as e:
            self.fail(409, str(e))
        except ValueError as e:
            self.fail(400, str(e))
        except Exception:
            self.fail(503, '操作失败，请检查服务日志后重试')

    def post_login(self, value):
        key = self.client_key()
        wait = THROTTLE.wait(key)
        if wait:
            self.send_json(429, {'error': '尝试次数过多，请 ' + str(max(1, round(wait / 60))) + ' 分钟后再试', 'retry_after': wait},
                           [('Retry-After', str(wait))])
            return
        username, password = value.get('username'), value.get('password')
        if not isinstance(username, str) or not isinstance(password, str) or not username or not password or len(username) > 128 or len(password) > 256:
            raise ValueError('请输入用户名和密码')
        with CTX.lock:
            expected = dict(CTX.auth)
        matched = secrets.compare_digest(username.encode(), expected['username'].encode()) & secrets.compare_digest(password.encode(), expected['password'].encode())
        if not matched:
            THROTTLE.fail(key)
            self.fail(401, '用户名或密码不正确')
            return
        THROTTLE.reset(key)
        token, session = SESSIONS.create(value.get('remember') is True)
        self.send_json(200, self.identity(session), [('Set-Cookie', cookie(token, session['remember']))])

    def post_logout(self, _value, _path, token):
        SESSIONS.drop(token)
        self.send_json(200, {'ok': True}, [('Set-Cookie', cookie('', clear=True))])

    def post_repair(self, value, path, _token):
        self.send_json(202, CTX.diagnostics.start_repair(reboot_only=path == '/api/modem/reboot', device=self.device(value)))

    def post_modems(self, value, path, _token):
        """Add a detected modem, change one, or remove one. The telephony driver reloads its device list when needed."""
        ports = path.endswith(('/add', '/delete')) or any(key in value for key in ('enabled', 'usb', 'data', 'audio', 'side'))
        with CTX.lock, CTX.diagnostics.repair_lock() if ports else nullcontext():
            before = CTX.modems.load()
            items = CTX.load()
            extensions = [e['number'] for e in items]
            driver = path.endswith(('/add', '/delete'))
            if ports:
                for device in CTX.modems.ids(before):
                    status = CTX.diagnostics.probe(device)
                    if status['active_channels'] != 0 or not status['safe_to_repair']:
                        self.fail(409, '有通话或短信任务，或状态未知，暂不能调整模组')
                        return
            restart = None
            if path.endswith('/add'):
                modem = CTX.modems.add(value, extensions, avoid=reserved_modem_ids(items))
            elif path.endswith('/delete'):
                modem = CTX.modems.remove(value.get('id'))
            else:
                modem, driver = CTX.modems.update(value, extensions)
                old = next(m for m in before if m['id'] == modem['id'])
                # the driver keeps its ports open: a modem that moved to other ports has to reconnect
                if old['enabled'] and modem['enabled'] and any(old[k] != modem[k] for k in ('usb', 'data', 'audio')):
                    restart = modem['id']
            try:
                CTX.apply_modems(driver, restart)
            except Exception:
                CTX.modems.save(before)
                try:
                    CTX.apply_modems(driver)   # back to the configuration of the previous list
                except Exception:
                    pass
                raise
        CACHE.clear()
        self.send_json(200, {'ok': True, 'id': modem['id'], **view_modems()})

    def post_bark(self, value, _path, _token):
        self.send_json(200, CTX.sms.save_bark_settings(value))

    def post_bark_test(self, value, _path, _token):
        self.send_json(200, CTX.sms.test_bark(value))

    def post_sms_send(self, value, _path, _token):
        with CTX.diagnostics.repair_lock(shared=True):
            result = CTX.sms.send({**value, 'device': self.device(value)})
        self.send_json(200, result)

    def post_sms_delete(self, value, _path, _token):
        has_ids, has_number = 'ids' in value, 'number' in value
        if has_ids == has_number:
            raise ValueError('请求参数不正确')
        if has_ids:
            ids = value['ids']
            if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or not all(isinstance(i, str) and 1 <= len(i) <= 64 for i in ids):
                raise ValueError('请求参数不正确')
            self.send_json(200, sms_delete(ids=ids))
            return
        number, through = value.get('number'), value.get('through')
        if not isinstance(number, str) or not 1 <= len(number) <= 64:
            raise ValueError('请求参数不正确')
        if type(through) not in (int, float) or not math.isfinite(through) or not 0 < through < 1e11:
            raise ValueError('请求参数不正确')
        self.send_json(200, sms_delete(key=number, through=through, device=self._history_device(value)))

    def post_calls_settings(self, value, _path, _token):
        self.send_json(200, CTX.calls.save_settings(value))

    def post_calls_delete(self, value, _path, _token):
        ids = value.get('ids')
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or not all(isinstance(i, str) and 1 <= len(i) <= 64 for i in ids):
            raise ValueError('请求参数不正确')
        self.send_json(200, CTX.calls.delete(ids))

    def post_blacklist(self, value, path, _token):
        number = value.get('number')
        if not isinstance(number, str):
            raise ValueError('请求参数不正确')
        key = (CTX.calls.unblock if path.endswith('/delete') else CTX.calls.block)(number)
        self.send_json(200, {'ok': True, 'number': key, **CTX.calls.blacklist()})

    def post_esim(self, value, path, _token):
        try:
            with CTX.diagnostics.repair_lock():
                device = self.device(value)
                if not self.quiet(device):
                    self.fail(409, '有通话或短信任务，或状态未知，暂不能操作 eSIM')
                    return
                if path.endswith('/profile'):
                    result = CTX.esim.profile(value.get('action'), value.get('iccid'), value.get('nickname'), device=device)
                elif path.endswith('/download'):
                    result = CTX.esim.download(value.get('activation'), value.get('confirmation'), device=device)
                else:
                    result = CTX.esim.notifications(value.get('action'), value.get('seq'), device=device)
        except CTX.esim.EsimError as error:
            self.fail(409, str(error))
            return
        self.send_json(200, result)

    @staticmethod
    def quiet(device):
        """No call, no SMS task and no queued command on this modem, and all of that is known."""
        return CTX.diagnostics.status(force=True, device=device).get('safe_to_repair') is True

    def post_network(self, value, path, _token):
        # Scanning, selecting and the data session take the modem off its network for a while.
        device = self.device(value)
        try:
            if path.endswith('/scan'):
                CTX.modem.start_scan(device, quiet=self.quiet)
            elif path.endswith('/data'):
                CTX.modem.start_data(value.get('enabled'), device, quiet=self.quiet)
            else:
                CTX.modem.start_select(value, device, quiet=self.quiet)
        except CTX.modem.ModemError as error:
            self.fail(409, str(error))
            return
        self.send_json(202, CTX.modem.network(device=device))

    def post_at(self, value, _path, _token):
        _, readonly = CTX.modem.check(value.get('command'))
        try:
            with CTX.diagnostics.repair_lock(shared=readonly):
                device = self.device(value)
                if not readonly and not self.quiet(device):
                    self.fail(409, '有通话或短信任务，或状态未知：现在只能发查询命令（以 ? 结尾）')
                    return
                result = CTX.modem.console(value.get('command'), value.get('timeout', 10), device)
            self.send_json(200, result)
        except CTX.modem.ModemError as error:
            self.fail(409, str(error))

    def post_password(self, value, _path, _token):
        CTX.change_password(value)
        SESSIONS.clear()
        self.send_json(200, {'ok': True}, [('Set-Cookie', cookie('', clear=True))])

    def post_extension(self, value, path, _token):
        delete = path.endswith('/delete')
        number = value.get('number', '')
        if not isinstance(number, str) or not re.fullmatch(r'[0-9]{4,6}', number):
            raise ValueError('分机号须为 4–6 位数字')
        with CTX.lock:
            items = CTX.load()
            existing = next((e for e in items if e['number'] == number), None)
            if delete:
                if not existing:
                    raise ValueError('分机不存在')
                items = [e for e in items if e['number'] != number]
            else:
                name = value.get('name', '')
                password = value.get('password', '') or (existing['password'] if existing else secrets.token_urlsafe(24))
                if not isinstance(name, str) or not isinstance(password, str) or not re.fullmatch(r'[\w .-]{1,40}', name) or not re.fullmatch(r'[A-Za-z0-9_!@#%+=.,:-]{12,80}', password):
                    raise ValueError('名称请使用中文、字母或数字；密码至少 12 位，支持字母、数字及 _!@#%+=.,:-')
                item = {'number': number, 'name': name, 'password': password}
                # outgoing line: a modem id, or null for the default modem; left as it was when not sent
                line = value['line'] if 'line' in value else (existing or {}).get('line')
                if line not in (None, ''):
                    if 'line' in value and line not in CTX.modems.ids():
                        raise ValueError('外呼线路不存在或已停用')
                    item['line'] = line
                items = [e for e in items if e['number'] != number] + [item]
            CTX.persist(sorted(items, key=lambda e: e['number']))
        CACHE.clear()
        self.send_json(200, {'ok': True, 'number': number, 'created': not delete and existing is None})
