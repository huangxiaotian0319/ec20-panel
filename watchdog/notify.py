#!/usr/bin/env python3
"""Bark alerts using saved panel targets; no modem or SMS database access."""
import concurrent.futures
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import urllib.request

DATA = Path(os.environ.get('EC20_NOTIFY_DATA', '/var/lib/asterisk/db'))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def deliver(url, title, body):
    payload = json.dumps({'title': title, 'body': body, 'group': 'EC20状态监控', 'isArchive': 1}, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=4) as response:
            return json.loads(response.read(65536)).get('code') == 200
    except Exception:
        return False  # Never log endpoint URLs, keys, or exception URLs.


def main(args):
    os.umask(0o077)
    with (DATA / 'watchdog-notify.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = json.loads((DATA / 'panel-sms-config.json').read_text())
        values = cfg.get('bark_targets', [])
        if 'bark_targets' not in cfg and cfg.get('bark_url'):
            values = [{'url': cfg['bark_url'], 'enabled': True}]
        targets = {hashlib.sha256(t['url'].encode()).hexdigest()[:32]: t['url']
                   for t in values if t.get('enabled', True) and t.get('url')}
        path = DATA / 'watchdog-notifications.json'
        events = json.loads(path.read_text()) if path.exists() else []
        now = time.time()
        if args and args[0] == 'enqueue':
            _, ident, title, body = args
            if not any(e['id'] == ident for e in events):
                events.append({'id': ident, 'title': title, 'body': body,
                               'created': now, 'targets': {k: {'attempts': 0, 'next': 0, 'state': 'pending'} for k in targets}})
        # Bound retention, retaining queued notifications for at most 7 days.
        events = [e for e in events if now - e['created'] < 604800][-100:]
        def save():
            tmp = path.with_suffix('.new')
            with tmp.open('w') as f:
                json.dump(events, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        save()  # Durable enqueue before attempting external delivery.
        jobs = []
        for e in events:
            for key, state in e['targets'].items():
                if state['state'] != 'pending':
                    continue
                if key not in targets:
                    state['state'] = 'cancelled'
                elif state['next'] <= now and len(jobs) < 8:
                    jobs.append((e, key, state))
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [(pool.submit(deliver, targets[k], e['title'], e['body']), state) for e, k, state in jobs]
            for future, state in futures:
                state['attempts'] += 1
                if future.result():
                    state['state'] = 'sent'
                elif state['attempts'] >= 10:
                    state['state'] = 'failed'
                else:
                    state['next'] = now + min(900, 60 * 2 ** (state['attempts'] - 1))
        save()
        counts = {k: sum(s['state'] == k for e in events for s in e['targets'].values()) for k in ('sent', 'pending', 'failed', 'cancelled')}
        print(json.dumps({'enabled_targets': len(targets), **counts}))


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except BlockingIOError:
        sys.exit(0)
    except Exception:
        print('Bark monitor: local queue/config error', file=sys.stderr)
        sys.exit(1)
