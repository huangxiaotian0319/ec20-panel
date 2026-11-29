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


TABLE = ("CREATE TABLE IF NOT EXISTS samples(device TEXT NOT NULL DEFAULT 'quectel0', ts INTEGER NOT NULL, dbm INTEGER, rsrp INTEGER, "
         "rsrq INTEGER, sinr INTEGER, registered INTEGER, PRIMARY KEY(device, ts))")


def init():
    with connect() as c:
        columns = [r[1] for r in c.execute('PRAGMA table_info(samples)')]
        if columns and 'device' not in columns:
            # samples from before several modems were supported belong to the first modem
            c.execute('ALTER TABLE samples RENAME TO samples_single')
            c.execute(TABLE)
            c.execute('INSERT INTO samples(ts,dbm,rsrp,rsrq,sinr,registered) SELECT ts,dbm,rsrp,rsrq,sinr,registered FROM samples_single')
            c.execute('DROP TABLE samples_single')
        c.execute(TABLE)
    path().chmod(0o600)


def record(sample, now=None, device='quectel0'):
    now = int(time.time() if now is None else now)
    with connect() as c:
        c.execute('INSERT OR REPLACE INTO samples(device,ts,dbm,rsrp,rsrq,sinr,registered) VALUES(?,?,?,?,?,?,?)',
                  (device, now, sample.get('dbm'), sample.get('rsrp'), sample.get('rsrq'), sample.get('sinr'), int(bool(sample.get('registered')))))
        if now % 3600 < 60:
            c.execute('DELETE FROM samples WHERE ts<?', (now - KEEP_SECONDS,))


def series(hours=24, now=None, points=240, device='quectel0'):
    """Averages per time bucket (at most `points` buckets); a bucket is registered only if every sample was."""
    if not 1 <= hours <= 24 * 30:
        raise ValueError('请求参数不正确')
    now = int(time.time() if now is None else now)
    since = now - hours * 3600
    size = max(60, hours * 3600 // points)
    with connect() as c:
        rows = c.execute(
            'SELECT (ts-?)/? AS bucket, ' + ', '.join('round(avg(%s)) AS %s' % (f, f) for f in FIELDS) +
            ', min(registered) AS registered, count(*) AS n FROM samples WHERE device=? AND ts>=? AND ts<=? GROUP BY bucket ORDER BY bucket',
            (since, size, device, since, now)).fetchall()
        latest = c.execute('SELECT * FROM samples WHERE device=? ORDER BY ts DESC LIMIT 1', (device,)).fetchone()
    return {
        'device': device, 'hours': hours, 'since': since, 'until': now, 'bucket_seconds': size,
        'points': [{'t': since + r['bucket'] * size, **{f: None if r[f] is None else int(r[f]) for f in FIELDS}, 'registered': bool(r['registered'])} for r in rows],
        'latest': dict(latest) if latest else None,
    }


def start(samples):
    """samples() returns {modem id: sample}; called once a minute."""
    init()

    def loop():
        while True:
            time.sleep(60 - time.time() % 60)
            try:
                now = time.time()
                for device, value in (samples() or {}).items():
                    record(value, now, device)
            except Exception:
                pass

    threading.Thread(target=loop, daemon=True).start()
