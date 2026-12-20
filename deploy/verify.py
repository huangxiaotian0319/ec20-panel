"""Post-deploy check for the EC20 panel. Run inside the asterisk container:

    docker exec asterisk-ec20-lan python3 /var/lib/asterisk/db/verify-panel.py

Goes through nginx (TLS, real host name) with the stored panel login. Read-only: no repair,
reboot, SMS or Bark request is ever sent with a valid CSRF token. Prints no credentials.
"""
import base64
import http.client
import json
import os
from pathlib import Path
import re
import socket
import ssl
import time

# Host name and LAN address come from the container environment (compose reads them from .env).
HOST, PORT = os.environ.get('EC20_PUBLIC_HOST', ''), int(os.environ.get('EC20_PANEL_PORT', '18080'))
ADDRESS = os.environ.get('EC20_VERIFY_ADDRESS') or os.environ.get('EC20_LAN_HOST', '')
assert HOST and ADDRESS, 'EC20_PUBLIC_HOST and EC20_LAN_HOST must be set (see .env)'
auth = json.loads(Path(os.environ.get('EC20_VERIFY_AUTH', '/var/lib/asterisk/db/panel-auth.json')).read_text())
# EC20_VERIFY_INSECURE=1: self-signed certificate (the installer's default) or the local rehearsal.
TLS = ssl._create_unverified_context() if '1' in (os.environ.get('EC20_VERIFY_INSECURE'), os.environ.get('EC20_TLS_SELF_SIGNED')) else ssl.create_default_context()


def request(path, method='GET', body=None, headers=None):
    time.sleep(0.2)  # stay well inside the nginx per-client rate limit
    c = http.client.HTTPSConnection(HOST, PORT, timeout=20)
    c.sock = TLS.wrap_socket(socket.create_connection((ADDRESS, PORT), 20), server_hostname=HOST)
    headers = dict(headers or {})
    payload = None
    if method == 'POST':
        payload = json.dumps({} if body is None else body)
        headers['Content-Type'] = 'application/json'
    c.request(method, path, payload, headers)
    r = c.getresponse()
    data = r.read()
    result = r.status, data, {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return result


def fetch(path, cookie):
    code, data, _ = request(path, headers={'Cookie': cookie})
    assert code == 200, (path, code)
    return json.loads(data)


code, body, headers = request('/')
assert code == 200 and b'id="app"' in body, code
assert "default-src 'self'" in headers.get('content-security-policy', '') and headers.get('x-frame-options') == 'DENY'
assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', body.decode())
assert assets, 'index.html references no built assets'
for asset in assets:
    code, data, h = request(asset)
    assert code == 200 and data and 'max-age' in h.get('cache-control', ''), (asset, code)
assert request('/sms')[0] == 200 and request('/assets/missing.js')[0] == 404
print('Static UI: index, %d assets, SPA fallback, security headers: passed' % len(assets))

code, body, _ = request('/api/session')
assert code == 200 and json.loads(body)['authenticated'] is False
basic = 'Basic ' + base64.b64encode((auth['username'] + ':' + auth['password']).encode()).decode()
for path in ('/api/diagnostics', '/api/extensions', '/api/sms/threads', '/api/incidents', '/api/bark', '/api/calls', '/api/blacklist', '/api/cellular', '/api/esim', '/api/sms/export.csv', '/api/modems', '/api/network'):
    code, _, h = request(path)
    assert code == 401 and 'www-authenticate' not in h, (path, code)
    assert request(path, headers={'Authorization': basic})[0] == 401, path
for path in ('/api/repair', '/api/modem/reboot', '/api/sms/send', '/api/sms/delete', '/api/extensions/save', '/api/password', '/api/calls/delete', '/api/blacklist/add', '/api/esim/profile', '/api/esim/download',
             '/api/modems/add', '/api/modems/update', '/api/modems/delete', '/api/network/scan', '/api/network/select', '/api/network/data', '/api/modem/at'):
    assert request(path, 'POST')[0] == 401, path
print('Unauthenticated access and legacy Basic auth: refused')

assert request('/api/login', 'POST', {'username': auth['username'], 'password': auth['password'] + 'x'})[0] == 401
code, body, headers = request('/api/login', 'POST', {'username': auth['username'], 'password': auth['password']})
assert code == 200, code
session = json.loads(body)
jar = headers['set-cookie']
assert jar.startswith('__Host-ec20_session=') and all(flag in jar for flag in ('HttpOnly', 'Secure', 'SameSite=Strict', 'Path=/'))
cookie = jar.split(';', 1)[0]
assert fetch('/api/session', cookie)['authenticated'] is True
print('Login: wrong password refused; session cookie is HttpOnly, Secure, SameSite=Strict')

d = fetch('/api/diagnostics', cookie)
assert 'repair' in d and 'host' in d
assert d['host']['fresh'] and d['host']['firewall_blocked'] and not d['host']['wwan_up']
assert d['host']['cron_enabled'] and d['host']['enabled']
print('Module:', d['state'], 'voice:', d['voice'], 'SMS:', d['sms'], 'SMS events:', d['sms_connected'])
print('Host snapshot: fresh; cellular Internet blocked; scheduled monitor enabled')
# Every enabled modem: reachable through its own device nodes, known to the driver, checked by the host watchdog.
listing = fetch('/api/modems', cookie)
active = [m for m in listing['modems'] if m['enabled']]
assert active and sum(m['default'] for m in active) == 1, 'no enabled modem, or no default one'
for m in active:
    line = '%s (%s) on USB port %s' % (m['label'], m['id'], m['usb'] or 'not bound yet')
    if not m['plugged']:
        print('Modem:', line + ': NOT PLUGGED IN')
        continue
    assert m['present'] and not m['problem'], (m['id'], m['problem'])
    for role in ('data', 'audio'):
        assert os.path.exists('/dev/ec20/%s-%s' % (m['id'], role)), (m['id'], role)
    own = fetch('/api/diagnostics?device=' + m['id'], cookie)
    assert own['device'] == m['id'] and own['usb_control'] and own['usb_audio'], m['id']
    assert fetch('/api/device?device=' + m['id'], cookie)['name'] == m['id'], m['id']
    assert own['host']['watchdog_state'] != 'unknown' and time.time() - own['host']['watchdog_checked_at'] < 200, (m['id'], 'the host watchdog has not checked this modem')
    print('Modem:', line + ':', own['state'], 'voice:', own['voice'], 'SMS:', own['sms'], 'spare AT port:', 'yes' if m['ports']['side'] else 'no')
assert request('/api/device?device=quectel10', headers={'Cookie': cookie})[0] == 400
print('Modems: %d configured, %d enabled, %d plugged in but not configured' % (len(listing['modems']), len(active), len(listing['detected'])))
device = fetch('/api/device', cookie)
assert device['state'] and 'level' in device['signal']
extensions = fetch('/api/extensions', cookie)
assert extensions['extensions'] and all('password' not in e for e in extensions['extensions'])
threads = fetch('/api/sms/threads', cookie)
assert 'threads' in threads and threads['health']['connected'] in (True, False)
incidents = fetch('/api/incidents?limit=20', cookie)
assert 'items' in incidents
assert request('/api/incidents?status=bad', headers={'Cookie': cookie})[0] == 400
code, body, _ = request('/api/incidents.csv', headers={'Cookie': cookie})
assert code == 200 and body.startswith(b'\xef\xbb\xbf')
availability = fetch('/api/availability', cookie)
assert len(availability['days']) == 14
system = fetch('/api/system', cookie)
assert system['panel_version'] and system['asterisk_version']
assert 'targets' in fetch('/api/bark', cookie)
calls = fetch('/api/calls?limit=5', cookie)
assert calls['enabled'] and set(calls['settings']) == {'notify_missed', 'notify_incoming'}, 'call log (CDR) is not active'
assert isinstance(fetch('/api/blacklist', cookie)['numbers'], list)
cellular = fetch('/api/cellular', cookie)
signal = fetch('/api/signal?hours=1', cookie)
esim = fetch('/api/esim', cookie)
network = fetch('/api/network', cookie)
assert network['available'] is False or {'mode', 'rat', 'roaming', 'registration', 'data', 'job', 'scan'} <= set(network), sorted(network)
print('Call log: active, %d calls recorded; blacklist: readable' % calls['total'])
print('Cellular details: %s; signal samples in the last hour: %d; eSIM: %s' % (
    '%s, %s, RSRP %s dBm, VoLTE %s' % (cellular['network']['act'] if cellular['network'] else 'no service', cellular['network']['band'] if cellular['network'] else '-',
                                        cellular['signal'].get('rsrp'), 'ready' if (cellular.get('ims') or {}).get('volte') else 'not ready') if cellular['available'] else 'unavailable (' + cellular['reason'] + ')',
    len(signal['points']), ('eUICC with %d profiles' % len(esim['profiles']) if esim['present'] else 'no eUICC in the modem') if esim['supported'] else 'not supported (' + esim['reason'] + ')'))
print('Network selection: %s' % ('operator %s, radio %s, roaming %s, 4G registration %s, data session %s' % (
    network['mode'], network['rat'], network['roaming'], network['registration']['lte'], {True: 'open', False: 'closed', None: 'unreadable'}[(network['data'] or {}).get('active')])
    if network['available'] else 'unavailable (' + network['reason'] + ')'))
print('API: device, %d extensions (no passwords listed), %d SMS threads, %d incidents, CSV, availability, system %s: passed'
      % (len(extensions['extensions']), len(threads['threads']), incidents['total'], system['panel_version']))

for path in ('/api/repair', '/api/modem/reboot', '/api/sms/send', '/api/sms/delete', '/api/sms/bark-test', '/api/calls/settings', '/api/calls/delete', '/api/blacklist/add', '/api/blacklist/delete', '/api/esim/profile', '/api/esim/download', '/api/esim/notifications',
             '/api/modems/add', '/api/modems/update', '/api/modems/delete', '/api/network/scan', '/api/network/select', '/api/network/data', '/api/modem/at'):
    assert request(path, 'POST', headers={'Cookie': cookie})[0] == 403, path
evil = {'Cookie': cookie, 'X-CSRF-Token': session['csrf'], 'Origin': 'https://evil.example'}
assert request('/api/logout', 'POST', headers=evil)[0] == 403
assert fetch('/api/session', cookie)['authenticated'] is True
print('CSRF token and origin checks: passed; no repair, reboot, SMS, Bark, network or AT request was executed')

assert request('/api/logout', 'POST', headers={'Cookie': cookie, 'X-CSRF-Token': session['csrf']})[0] == 200
assert request('/api/diagnostics', headers={'Cookie': cookie})[0] == 401
print('Logout: session revoked')
print('PASS: EC20 panel verified')
