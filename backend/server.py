import ipaddress
import time
import sms
import diagnostics
import eventlog
import panelapi
import calls
import esim
import metrics
import modem
import json
import os
import re
import secrets
import signal
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path('/etc/asterisk')
DATA = Path('/var/lib/asterisk/db')
LOCK = threading.Lock()
WAN_IFACE = os.environ.get('EC20_WAN_IFACE', 'pppoe-wan')
# Loaded on top of whatever modules.conf already lists: CDR storage for the call log, DB_EXISTS for the blacklist.
REQUIRED_MODULES = ('func_cdr.so', 'func_db.so', 'cdr_sqlite3_custom.so')

def atomic(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(value)
    tmp.chmod(0o600)
    tmp.replace(path)

def cli(command):
    result = subprocess.run(['asterisk', '-rx', command], capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError('Asterisk 暂未就绪，请稍后刷新')
    return result.stdout.strip()

diagnostics.configure(cli, sms)
calls.configure(cli, sms)

def sync_ipv6_transport(reload=False):
    address = None
    try:
        lines = Path('/proc/net/if_inet6').read_text().splitlines()
    except OSError:  # IPv6 disabled on this host
        return False
    for line in lines:
        fields = line.split()
        if len(fields) == 6 and fields[5] == WAN_IFACE and fields[3] == '00':
            candidate = ipaddress.IPv6Address(int(fields[0],16))
            flags = int(fields[4], 16)
            if candidate.is_global and not flags & (0x40 | 0x08 | 0x20):
                address = str(candidate)
                break
    if not address:
        return False
    path = DATA / 'panel-pjsip-base.conf'
    original = path.read_text()
    block = '[transport-udp6]\ntype=transport\nprotocol=udp\nbind=['+address+']:5060\nallow_reload=yes\n'
    updated = re.sub(r'(?ms)^\[transport-udp6\].*?(?=^\[|\Z)',lambda m:block,original)
    updated = re.sub(
        r'(?ms)^\[lan-endpoint\]\(!\)[^\n]*\n.*?(?=^\[|\Z)',
        lambda match: re.sub(r'(?m)^media_address=.*$', 'media_address='+address, match.group()),
        updated,
    )
    if updated == original:
        return False
    config = ROOT / 'pjsip.conf'
    original_config = config.read_text()
    try:
        atomic(path,updated)
        atomic(config,render(load()))
        if reload:
            cli('module reload res_pjsip.so')
    except Exception:
        atomic(path,original)
        atomic(config,original_config)
        raise
    return True

def watch_ipv6_transport():
    while True:
        time.sleep(30)
        try:
            with LOCK:
                sync_ipv6_transport(reload=True)
        except Exception:
            print('IPv6 transport refresh deferred',flush=True)

def load():
    return json.loads((DATA / 'panel-extensions.json').read_text())

def render(items):
    text = (DATA / 'panel-pjsip-base.conf').read_text()
    for e in items:
        n = e['number']
        text += f'\n[{n}](lan-endpoint)\nauth=auth{n}\naors={n}\ncallerid={e["name"]} <{n}>\n[auth{n}]\ntype=auth\nauth_type=userpass\nusername={n}\npassword={e["password"]}\n[{n}]\ntype=aor\nmax_contacts=2\nremove_existing=yes\n'
    return text

def loaded_modules():
    try:
        return set(re.findall(r'(?m)^\s*load\s*=>?\s*(\S+)', (ROOT / 'modules.conf').read_text()))
    except OSError:
        return set()

def ensure_asterisk_config():
    """Modules and CDR settings the call log and the blacklist need. Runs before Asterisk starts; changes nothing when already in place."""
    path = ROOT / 'modules.conf'
    missing = [m for m in REQUIRED_MODULES if m not in loaded_modules()]
    if missing:
        atomic(path, path.read_text().rstrip('\n') + '\n' + ''.join('load=' + m + '\n' for m in missing))
    for name, wanted in (('cdr.conf', '[general]\nenable=yes\nunanswered=yes\n'), ('cdr_sqlite3_custom.conf', calls.CDR_CONF)):
        target = ROOT / name
        if not target.exists() or target.read_text() != wanted:
            atomic(target, wanted)

def sync_incoming(items, reload=False):
    path = ROOT / 'extensions.conf'
    targets = '&'.join('PJSIP/'+e['number'] for e in items)
    action = 'Dial('+targets+',45)' if targets else 'Hangup()'
    text = '[general]\nstatic=yes\nwriteprotect=yes\n[from-lan]\nexten => 600,1,Answer()\n same => n,Echo()\n same => n,Hangup()\n'
    for e in items:
        text += 'exten => '+e['number']+',1,Dial(PJSIP/'+e['number']+',30)\n same => n,Hangup()\n'
    text += 'exten => _X.,1,Dial(Quectel/quectel0/${EXTEN},60)\n same => n,Hangup()\nexten => _+X.,1,Dial(Quectel/quectel0/${EXTEN},60)\n same => n,Hangup()\n'
    text += '[incoming-mobile]\n'
    # The blacklist check is only written when DB_EXISTS is available; without it every call rings as before.
    if 'func_db.so' in loaded_modules():
        text += 'exten => s,1,GotoIf($[${DB_EXISTS('+calls.FAMILY+'/${CALLERID(num)})}]?blocked,1)\n same => n,'+action+'\n same => n,Hangup()\n'
        text += 'exten => blocked,1,Set(CDR(userfield)=blocked)\n same => n,Hangup(21)\n'
    else:
        text += 'exten => s,1,'+action+'\n same => n,Hangup()\n'
    text += 'exten => sms,1,AGI(/opt/ec20-panel/sms.py,agi)\n same => n,Hangup()\nexten => report,1,Hangup()\nexten => ussd,1,Hangup()\n'
    atomic(path, text)
    if reload:
        cli('dialplan reload')

def persist(items):
    old_config = (ROOT / 'pjsip.conf').read_text()
    atomic(ROOT / 'pjsip.conf', render(items))
    try:
        cli('module reload res_pjsip.so')
    except Exception:
        atomic(ROOT / 'pjsip.conf', old_config)
        raise
    atomic(DATA / 'panel-extensions.json', json.dumps(items, ensure_ascii=False))
    sync_incoming(items, reload=True)

def initialize():
    DATA.mkdir(exist_ok=True)
    if not (DATA / 'panel-auth.json').exists():
        atomic(DATA / 'panel-auth.json', json.dumps({'username': 'admin', 'password': secrets.token_urlsafe(24)}))
    if not (DATA / 'panel-extensions.json').exists() and not (ROOT / 'pjsip.conf').exists():
        # Fresh install: the installer provides panel-pjsip-base.conf; start with two extensions.
        items = [{'number': n, 'name': '分机 '+n, 'password': secrets.token_urlsafe(18)} for n in ('1001', '1002')]
        atomic(DATA / 'panel-extensions.json', json.dumps(items, ensure_ascii=False))
    if not (ROOT / 'pjsip.conf').exists():
        atomic(ROOT / 'pjsip.conf', render(load()))
    if not (DATA / 'panel-extensions.json').exists():
        original = (ROOT / 'pjsip.conf').read_text()
        sections = list(re.finditer(r'^\[([^\]]+)\](?:\([^\n]*\))?\s*$', original, re.M))
        blocks = {}
        for i, match in enumerate(sections):
            blocks.setdefault(match[1], []).append(original[match.end():sections[i+1].start() if i+1 < len(sections) else len(original)])
        items = []
        for n in ('1001', '1002'):
            match = re.search(r'^password=(.+)$', ''.join(blocks.get('auth'+n, [])), re.M)
            if not match:
                raise RuntimeError('Cannot import existing SIP credentials')
            items.append({'number': n, 'name': '分机 '+n, 'password': match[1].strip()})
        first = re.search(r'^\[1001\]', original, re.M)
        if not first:
            raise RuntimeError('Cannot identify existing SIP configuration')
        atomic(DATA / 'panel-pjsip-base.conf', original[:first.start()])
        atomic(ROOT / 'pjsip.before-panel.conf.bak', original)
        atomic(DATA / 'panel-extensions.json', json.dumps(items, ensure_ascii=False))

def signal_sample():
    device = panelapi.view_device()
    sample = {'dbm': device['signal']['dbm'], 'registered': device['registered']}
    if modem.available():
        try:
            quality = modem.signal()
            sample.update({k: quality[k] for k in ('rsrp', 'rsrq', 'sinr')})
        except Exception:
            pass
    return sample

def change_panel_password(value):
    current = value.get('current_password')
    password = value.get('new_password')
    confirmation = value.get('confirm_password')
    if not all(isinstance(item, str) for item in (current, password, confirmation)):
        raise ValueError('请完整填写旧密码和两次新密码')
    if not 12 <= len(password) <= 80 or any(ord(char) < 32 or ord(char) == 127 for char in password):
        raise ValueError('新密码须为 12–80 个字符，不能包含控制字符')
    if password != confirmation:
        raise ValueError('两次输入的新密码不一致')
    with LOCK:
        if not secrets.compare_digest(current.encode('utf-8'), AUTH['password'].encode('utf-8')):
            raise ValueError('旧密码不正确')
        updated = {'username': AUTH['username'], 'password': password}
        atomic(DATA / 'panel-auth.json', json.dumps(updated, ensure_ascii=False))
        AUTH.clear()
        AUTH.update(updated)

if __name__ == '__main__':
    os.umask(0o077)
    initialize()
    ensure_asterisk_config()
    sync_ipv6_transport()
    sms.start()
    sync_incoming(load())
    AUTH = json.loads((DATA / 'panel-auth.json').read_text())
    panelapi.configure(cli=cli, load=load, persist=persist, lock=LOCK, auth=AUTH, change_password=change_panel_password, sms=sms, diagnostics=diagnostics, eventlog=eventlog, modem=modem, calls=calls, metrics=metrics, esim=esim)
    Path('/tmp/asterisk').mkdir(exist_ok=True)
    process = subprocess.Popen(['asterisk', '-f', '-vv'])
    threading.Thread(target=watch_ipv6_transport,daemon=True).start()
    calls.start()
    metrics.start(signal_sample)
    server = ThreadingHTTPServer(('127.0.0.1', 18081), panelapi.Handler)
    def stop(*_):
        process.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print('EC20 management backend listening on 127.0.0.1:18081', flush=True)
    code = process.wait()
    server.shutdown()
    raise SystemExit(code)
