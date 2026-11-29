#!/bin/sh
# Real-Asterisk self-test of everything the panel adds to the telephony path. Run it inside a throwaway
# container of the panel image; it uses no modem, no network and no live data:
#   docker run --rm --network none --cap-drop ALL --tmpfs /var/lib/asterisk/db \
#     -v <dir of this file>:/t:ro <image> sh /t/selftest.sh [panel code dir]
# 1. Inbound SMS hand-off: Local channel -> dialplan -> AGI -> sms.py -> SQLite, bodies up to 1000 characters.
# 2. The configuration server.py writes (modules, CDR) loads, and the dialplan it generates behaves:
#    ordinary callers reach Dial, blacklisted callers are rejected, every call leaves CDR rows.
# 3. Two modems: the driver loads both sections of the generated quectel.conf, calls and messages are
#    attributed to the right modem, an extension dials out through its own line, and the driver adds and
#    drops devices on reload.
set -eu
CODE=${1:-/opt/ec20-panel}
W=/tmp/selftest
rm -rf "$W"
mkdir -p "$W/etc" "$W/run" "$W/log" "$W/db" "$W/spool" "$W/data"
[ -f /var/lib/asterisk/db/panel-sms.sqlite3 ] && { echo 'ABORT: SMS data present; run only in a throwaway container'; exit 2; }
echo '{}' > /var/lib/asterisk/db/panel-sms-config.json
printf '[directories]\nastetcdir => %s/etc\nastrundir => %s/run\nastlogdir => %s/log\nastdbdir => %s/db\nastspooldir => %s/spool\n' "$W" "$W" "$W" "$W" "$W" > "$W/etc/asterisk.conf"
# Hardware-free subset of the production module list; server.py adds what the new features need.
printf '[modules]\nautoload=no\nload=pbx_config.so\nload=app_dial.so\nload=app_echo.so\nload=bridge_simple.so\nload=res_timing_timerfd.so\nload=func_callerid.so\nload=res_speech.so\nload=res_agi.so\nload=chan_quectel.so\nload=func_env.so\nload=res_clioriginate.so\n' > "$W/etc/modules.conf"
printf '[general]\n[logfiles]\nmessages => notice,warning,error\n' > "$W/etc/logger.conf"
CASES='70 255 256 300 1000'
python3 - "$W" "$CODE" $CASES <<'PY'
import base64, pathlib, sys
w, code, cases = sys.argv[1], sys.argv[2], [int(x) for x in sys.argv[3:]]
sys.path.insert(0, code)
import server, modems
server.ROOT, server.DATA = pathlib.Path(w + '/etc'), pathlib.Path(w + '/data')
# Two configured modems that are not plugged in (this container must not look at the router's real one):
# the second rings only extension 1002, and 1002 dials out through it.
modems.DATA, modems.SYS = server.DATA, pathlib.Path(w + '/no-sysfs')
modems.save([{'id': 'quectel0', 'usb': '9-1', 'data': 2, 'audio': 1, 'side': 3},
             {'id': 'quectel1', 'usb': '9-2', 'data': 2, 'audio': 1, 'side': 3, 'ring': ['1002']}])
server.sync_quectel()
server.ensure_asterisk_config()
server.sync_incoming([{'number': '1001', 'name': 'a', 'password': 'x'}, {'number': '1002', 'name': 'b', 'password': 'y', 'line': 'quectel1'}])
plan = '[selftest]\n'
for n in cases:
    body = ''.join(chr(0x4e00 + (i * 7 + n) % 3000) for i in range(n))
    open('%s/c%d.txt' % (w, n), 'w', encoding='utf-8').write(body)
    open('%s/c%d.b64' % (w, n), 'w').write(base64.b64encode(body.encode()).decode())
    plan += ('exten => c%d,1,Answer()\n same => n,Set(SMS_BASE64=${FILE(%s/c%d.b64)})\n same => n,Set(SMS_TS=selftest-c%d)\n'
             ' same => n,AGI(%s/sms.py,agi)\n same => n,Hangup()\n') % (n, w, n, n, code)
# Callers enter the generated incoming context exactly where the modem driver would put them.
for name, number in (('ok', '13900000001'), ('bad', '13800138000'), ('bad86', '+8613800138000'), ('anon', '')):
    plan += 'exten => %s,1,Set(CALLERID(num)=%s)\n same => n,Goto(incoming-mobile,s,1)\n' % (name, number)
plan += 'exten => out,1,Dial(Quectel/quectel0/10086,60)\n same => n,Hangup()\n'
# The driver sets QUECTELNAME on every channel it creates; these stand in for the second modem.
plan += 'exten => in1,1,Set(CALLERID(num)=13900000003)\n same => n,Set(QUECTELNAME=quectel1)\n same => n,Goto(incoming-mobile,s,1)\n'
plan += 'exten => in0,1,Set(CALLERID(num)=13900000004)\n same => n,Set(QUECTELNAME=quectel0)\n same => n,Goto(incoming-mobile,s,1)\n'
plan += 'exten => bad1,1,Set(CALLERID(num)=13800138000)\n same => n,Set(QUECTELNAME=quectel1)\n same => n,Goto(incoming-mobile,s,1)\n'
plan += 'exten => out1,1,Goto(from-lan-quectel1,10086,1)\n'
plan += 'exten => loc1,1,Goto(from-lan-quectel1,1001,1)\n'
plan += ('exten => sms1,1,Answer()\n same => n,Set(SMS_BASE64=${FILE(%s/c%d.b64)})\n same => n,Set(SMS_TS=selftest-modem1)\n'
         ' same => n,Set(QUECTELNAME=quectel1)\n same => n,AGI(%s/sms.py,agi)\n same => n,Hangup()\n') % (w, cases[0], code)
plan += 'exten => ans,1,Set(CALLERID(num)=13900000002)\n same => n,Dial(Local/pick@selftest,10)\n same => n,Hangup()\n'
plan += 'exten => pick,1,Answer()\n same => n,Wait(8)\n same => n,Hangup()\n'
with open(w + '/etc/extensions.conf', 'a') as f:
    f.write(plan)
PY
asterisk -C "$W/etc/asterisk.conf" -f > "$W/console.log" 2>&1 &
booted=0
for i in $(seq 1 40); do
  if asterisk -C "$W/etc/asterisk.conf" -rx 'core waitfullybooted' > /dev/null 2>&1; then booted=1; break; fi
  sleep 1
done
[ "$booted" = 1 ] || { echo 'ABORT: test Asterisk did not start'; tail -20 "$W/console.log"; exit 2; }
rx() { asterisk -C "$W/etc/asterisk.conf" -rx "$1"; }
for n in $CASES; do rx "channel originate Local/c$n@selftest application Wait 1" > /dev/null; done
rx "channel originate Local/sms1@selftest application Wait 1" > /dev/null
python3 - "$W" "$CODE" $CASES <<'PY'
import os, pathlib, sqlite3, subprocess, sys, time
w, code, cases = sys.argv[1], sys.argv[2], [int(x) for x in sys.argv[3:]]
sys.path.insert(0, code)
import calls, modems, server
bad = 0
def check(ok, text):
    global bad
    bad += not ok
    print('  %s %s' % ('ok  ' if ok else 'FAIL', text))
def rx(command):
    return subprocess.run(['asterisk', '-C', w + '/etc/asterisk.conf', '-rx', command], capture_output=True, text=True, timeout=10).stdout
def originate(exten, hold=1):
    rx('channel originate Local/%s@selftest application Wait %d' % (exten, hold))
    time.sleep(hold + 1.5)

print('SMS hand-off (AGI):')
want = {n: open('%s/c%d.txt' % (w, n), encoding='utf-8').read() for n in cases}
got, deadline = {}, time.time() + 20
devices = {}
while time.time() < deadline and len(got) < len(cases) + 1:
    time.sleep(0.5)
    try:
        c = sqlite3.connect('/var/lib/asterisk/db/panel-sms.sqlite3')
        rows = c.execute("SELECT source_ts,body,device FROM messages WHERE direction='in'").fetchall()
        got, devices = {r[0]: r[1] for r in rows}, {r[0]: r[2] for r in rows}
        c.close()
    except sqlite3.Error:
        pass
for n in cases:
    check(got.get('selftest-c%d' % n) == want[n], '%4d characters / %4d bytes stored intact' % (n, len(want[n].encode())))
check(devices.get('selftest-c%d' % cases[0]) == 'quectel0' and devices.get('selftest-modem1') == 'quectel1' and got.get('selftest-modem1') == want[cases[0]],
      'a message is stored under the modem the driver names (QUECTELNAME)')

print('Modules and CDR:')
modules = rx('module show')
for name in ('func_cdr.so', 'func_db.so', 'cdr_sqlite3_custom.so', 'chan_quectel.so'):
    check(name in modules, name + ' loaded')
check('Logging:                    Enabled' in rx('cdr show status'), 'CDR logging enabled')
check('DB_EXISTS' in rx('core show function DB_EXISTS'), 'DB_EXISTS available to the dialplan')
plan = rx('dialplan show incoming-mobile')
check('DB_EXISTS(ec20-blacklist/${CALLERID(num)})' in plan and "'blocked'" in plan, 'incoming context carries the blacklist check')

print('Blacklist through the real Asterisk database:')
calls.configure(rx, None)
calls.CDR_DB = pathlib.Path(w + '/log/master.db')
key = calls.block('+8613800138000')
listed = calls.blacklist()['numbers']
check(key == '13800138000' and [n['number'] for n in listed] == ['13800138000'] and listed[0]['added'] > 0, 'block() stores the number, blacklist() reads it back as one entry')
for exten in ('ok', 'bad', 'bad86', 'anon', 'out', 'in1', 'in0', 'bad1', 'out1', 'loc1'):
    originate(exten)
originate('ans', hold=3)
calls.unblock('13800138000')
check(calls.blacklist()['numbers'] == [], 'unblock() removes every stored form')
originate('bad')
time.sleep(2)

c = sqlite3.connect(w + '/log/master.db'); c.row_factory = sqlite3.Row
rows = [dict(r) for r in c.execute('SELECT * FROM cdr ORDER BY AcctId')]
if os.environ.get('SELFTEST_ROWS'):
    for r in rows:
        print('    row', r)
def legs(exten, nth=0):
    ids = []
    for r in rows:
        if r['channel'].startswith('Local/%s@selftest' % exten) and r['linkedid'] not in ids:
            ids.append(r['linkedid'])
    return [r for r in rows if ids and r['linkedid'] == ids[min(nth, len(ids) - 1)]]
check(all(str(r['calldate']).replace('.', '', 1).isdigit() for r in rows) and bool(rows), 'CDR rows written with a numeric start time (%d rows)' % len(rows))
check(any(r['lastapp'] == 'Dial' and 'PJSIP/1001&PJSIP/1002' in r['lastdata'] for r in legs('ok')) and not any(r['userfield'] for r in legs('ok')), 'ordinary caller reaches Dial(all extensions)')
check(any(r['userfield'] == 'blocked' for r in legs('bad')) and not any(r['lastapp'] == 'Dial' for r in legs('bad')), 'blacklisted caller is rejected before Dial')
check(any(r['userfield'] == 'blocked' for r in legs('bad86')) and not any(r['lastapp'] == 'Dial' for r in legs('bad86')), 'the +86 form of the same number is rejected too')
check(any(r['lastapp'] == 'Dial' for r in legs('anon')) and not any(r['userfield'] for r in legs('anon')), 'caller without a number still rings')
check(any(r['lastapp'] == 'Dial' and r['lastdata'].startswith('Quectel/quectel0/10086') for r in legs('out')), 'outbound attempt through the modem driver is logged with its dial string')
check(any(r['disposition'] == 'ANSWERED' and int(r['billsec']) >= 2 and int(r['duration']) >= int(r['billsec']) and r['dstchannel'] for r in legs('ans')), 'answered call logged with talk time and answering channel')
check(any(r['lastapp'] == 'Dial' for r in legs('bad', 1)) and not any(r['userfield'] for r in legs('bad', 1)), 'after unblock the same caller rings again')

print('Two modems:')
def dialed(exten):
    return [r['lastdata'] for r in legs(exten) if r['lastapp'] == 'Dial']
check(dialed('in1') == ['PJSIP/1002,45'], 'a call on the second modem rings only the extensions chosen for it')
check(dialed('in0') == ['PJSIP/1001&PJSIP/1002,45'], 'a call on the first modem rings every extension')
check(any(r['userfield'] == 'blocked' for r in legs('bad1')) and not dialed('bad1'), 'the blacklist applies before the per-modem ring list')
check(dialed('out1') == ['Quectel/quectel1/10086,60'], 'an extension on the second line dials out through the second modem')
check(dialed('loc1') == ['PJSIP/1001,30'], 'in a line context another extension is still reached directly')
def names():
    return sorted(line.split()[0] for line in rx('quectel show devices').splitlines() if line.startswith('quectel'))
check(names() == ['quectel0', 'quectel1'], 'the driver loaded both modems of the generated quectel.conf')
modems.DATA, modems.SYS = pathlib.Path(w + '/data'), pathlib.Path(w + '/no-sysfs')
server.ROOT, server.DATA, server.cli = pathlib.Path(w + '/etc'), modems.DATA, rx
items = modems.load()
modems.save(items + [{'id': 'quectel2', 'usb': '9-3', 'data': 2, 'audio': 1, 'side': 3}])
check(server.sync_quectel(reload=True) and names() == ['quectel0', 'quectel1', 'quectel2'], 'a modem added in the panel is loaded by "quectel reload gracefully"')
modems.save([m for m in modems.load() if m['id'] != 'quectel1'])
server.sync_quectel(reload=True)
deadline = time.time() + 45
while time.time() < deadline and names() != ['quectel0', 'quectel2']:
    time.sleep(1)
check(names() == ['quectel0', 'quectel2'], 'a removed modem is dropped by the driver, the others stay')
print('self-test: %s' % ('FAILED' if bad else 'PASS'))
sys.exit(1 if bad else 0)
PY
