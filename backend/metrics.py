"""Signal history: one sample a minute in a small SQLite file, 30 days kept."""
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

DATA = Path('/var/lib/asterisk/db')
KEEP_SECONDS = 30 * 86400
FIELDS = ('dbm', 'rsrp', 'rsrq', 'sinr')


def path():
    return DATA / 'panel-metrics.sqlite3'


@contextmanager
def connect():
    c = sqlite3.connect(path(), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    with connect() as c:
        c.execute('CREATE TABLE IF NOT EXISTS samples(ts INTEGER PRIMARY KEY, dbm INTEGER, rsrp INTEGER, rsrq INTEGER, sinr INTEGER, registered INTEGER)')
    path().chmod(0o600)


def record(sample, now=None):
    now = int(time.time() if now is None else now)
    with connect() as c:
        c.execute('INSERT OR REPLACE INTO samples(ts,dbm,rsrp,rsrq,sinr,registered) VALUES(?,?,?,?,?,?)',
                  (now, sample.get('dbm'), sample.get('rsrp'), sample.get('rsrq'), sample.get('sinr'), int(bool(sample.get('registered')))))
        if now % 3600 < 60:
            c.execute('DELETE FROM samples WHERE ts<?', (now - KEEP_SECONDS,))


def series(hours=24, now=None, points=240):
    """Averages per time bucket (at most `points` buckets); a bucket is registered only if every sample was."""
    if not 1 <= hours <= 24 * 30:
        raise ValueError('请求参数不正确')
    now = int(time.time() if now is None else now)
    since = now - hours * 3600
    size = max(60, hours * 3600 // points)
    with connect() as c:
        rows = c.execute(
            'SELECT (ts-?)/? AS bucket, ' + ', '.join('round(avg(%s)) AS %s' % (f, f) for f in FIELDS) +
            ', min(registered) AS registered, count(*) AS n FROM samples WHERE ts>=? AND ts<=? GROUP BY bucket ORDER BY bucket',
            (since, size, since, now)).fetchall()
        latest = c.execute('SELECT * FROM samples ORDER BY ts DESC LIMIT 1').fetchone()
    return {
        'hours': hours, 'since': since, 'until': now, 'bucket_seconds': size,
        'points': [{'t': since + r['bucket'] * size, **{f: None if r[f] is None else int(r[f]) for f in FIELDS}, 'registered': bool(r['registered'])} for r in rows],
        'latest': dict(latest) if latest else None,
    }


def start(sample):
    init()

    def loop():
        while True:
            time.sleep(60 - time.time() % 60)
            try:
                value = sample()
                if value:
                    record(value)
            except Exception:
                pass

    threading.Thread(target=loop, daemon=True).start()
