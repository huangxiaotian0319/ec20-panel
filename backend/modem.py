"""The modem's spare AT port: cellular details, network selection and the AT console.

chan_quectel owns the main AT port. Its command queue cannot be used for queries: it logs every
answer, and a reply it cannot frame (AT+QTEMP on the EC20) makes it time out and reconnect the
modem. Quectel modems expose a second AT port (ttyUSB3 on the EC20/EC25); what is sent there
never reaches the driver. The status pages only send the reads in QUERIES. Settings are written
by the network selection (operator, radio technology, roaming, data session) and by the console,
which takes one AT command from the administrator and refuses the ones in REFUSED.
Every function takes the id of the modem; without one the default modem is meant.
"""
import fcntl
import modems
import os
import re
import select
import sys
import termios
import threading
import time
import tty

_locks = {}
_guard = threading.Lock()
FINAL = re.compile(r'\r\n(OK|ERROR|\+CM[ES] ERROR:[^\r\n]*)\r\n$')
QUERIES = {
    'network': 'AT+QNWINFO',
    'cell': 'AT+QENG="servingcell"',
    'quality': 'AT+QCSQ',
    'operator': 'AT+QSPN',
    'iccid': 'AT+QCCID',
    'pin': 'AT+CPIN?',
    'sim_slot': 'AT+QSIMSTAT?',
    'ims': 'AT+QCFG="ims"',
    'scan_mode': 'AT+QCFG="nwscanmode"',
    'contexts': 'AT+CGDCONT?',
    'active': 'AT+CGACT?',
    'temperature': 'AT+QTEMP',
    'firmware': 'AT+QGMR',
}
BANDWIDTH_MHZ = {0: 1.4, 1: 3, 2: 5, 3: 10, 4: 15, 5: 20}
SCAN_MODES = {0: '自动', 1: '仅 GSM', 2: '仅 WCDMA', 3: '仅 LTE'}
WAIT = 5   # seconds a query waits for the spare port before it gives up
_cache = {}


class ModemError(Exception):
    pass


class ModemBusy(ModemError):
    """The spare port is in use (a network scan, lpac) or another operation holds the modem."""


def port(device=None):
    """Path of the modem's spare AT port, or None when it has none (not plugged in, or the model has no spare port)."""
    return modems.side_port(device or modems.default_id())


def lock(device=None):
    """One user of a modem's spare port at a time (queries here, lpac in esim.py)."""
    with _guard:
        return _locks.setdefault(device or modems.default_id(), threading.Lock())


def available(device=None):
    return port(device) is not None


def exchange(command, timeout=3.0, device=None):
    """Send one line to the spare AT port and return the raw reply up to the final result code."""
    fd = os.open(port(device), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        # The watchdog uses the same port from a separate process.
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ModemBusy('备用 AT 口正被其他操作占用') from None
        tty.setraw(fd)
        attrs = termios.tcgetattr(fd)
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIOFLUSH)
        os.write(fd, (command + '\r').encode('ascii'))
        data = b''
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if select.select([fd], [], [], 0.1)[0]:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                data += chunk
                if FINAL.search(data.decode('ascii', 'replace')):
                    return data.decode('ascii', 'replace')
        raise ModemError('模组没有在限定时间内应答')
    finally:
        os.close(fd)


def at(name, timeout=3.0, device=None):
    """Run one whitelisted query; returns its information lines (echo and final OK removed)."""
    lines = send(QUERIES[name], timeout, device)
    if not lines or lines[-1] != 'OK':
        raise ModemError(lines[-1] if lines else '空应答')
    return lines[:-1]


def send(command, timeout=3.0, device=None):
    """Send one command; returns the reply lines with the final result code, without the echo."""
    busy = lock(device)
    if not busy.acquire(timeout=WAIT):
        raise ModemBusy('备用 AT 口正被其他操作占用')
    try:
        text = exchange(command, timeout, device)
    finally:
        busy.release()
    lines = [line.strip() for line in text.replace('\r', '\n').split('\n') if line.strip()]
    return lines[1:] if lines and lines[0] == command else lines


def _args(line):
    """'+QCFG: "ims",1,1' -> ['ims', '1', '1']"""
    body = line.split(':', 1)[1] if ':' in line else line
    return [part.strip().strip('"') for part in re.findall(r'"[^"]*"|[^,]+', body)]


def _num(value, base=10):
    try:
        return int(value, base)
    except (TypeError, ValueError):
        return None


def parse_network(lines):
    f = _args(lines[0]) if lines else []
    if len(f) < 4:
        return None
    return {'act': f[0], 'plmn': f[1], 'band': f[2], 'channel': _num(f[3])}


def parse_cell(lines):
    f = _args(lines[0]) if lines else []
    if len(f) < 3 or f[0] != 'servingcell':
        return None
    cell = {'state': f[1], 'rat': f[2]}
    if f[2] == 'LTE' and len(f) >= 17:
        cell_id = _num(f[6], 16)
        cell.update({
            'duplex': f[3], 'mcc': f[4], 'mnc': f[5], 'cell_id': f[6],
            'enb': cell_id >> 8 if cell_id is not None else None, 'sector': cell_id & 0xff if cell_id is not None else None,
            'pci': _num(f[7]), 'earfcn': _num(f[8]), 'band': _num(f[9]),
            'bandwidth_mhz': BANDWIDTH_MHZ.get(_num(f[11])), 'tac': f[12],
            'rsrp': _num(f[13]), 'rsrq': _num(f[14]), 'rssi': _num(f[15]), 'sinr': _num(f[16]),
        })
    return cell


def parse_quality(lines):
    """+QCSQ: "LTE",<rssi>,<rsrp>,<sinr>,<rsrq>; SINR is reported in 0.2 dB steps above -20 dB."""
    f = _args(lines[0]) if lines else []
    if len(f) < 5 or f[0] != 'LTE':
        return {'rat': f[0] if f else None, 'rssi': _num(f[1]) if len(f) > 1 else None, 'rsrp': None, 'sinr': None, 'rsrq': None}
    sinr = _num(f[3])
    return {'rat': 'LTE', 'rssi': _num(f[1]), 'rsrp': _num(f[2]), 'sinr': round(sinr / 5 - 20) if sinr is not None else None, 'rsrq': _num(f[4])}


def parse_contexts(contexts, active):
    state = {}
    for line in active:
        f = _args(line)
        if len(f) >= 2 and _num(f[0]) is not None:
            state[_num(f[0])] = f[1] == '1'
    result = []
    for line in contexts:
        f = _args(line)
        if len(f) >= 3 and _num(f[0]) is not None:
            result.append({'cid': _num(f[0]), 'apn': f[2], 'active': state.get(_num(f[0]), False)})
    return result


def signal(device=None):
    """One cheap query for the signal history sampler."""
    return parse_quality(at('quality', device=device))


def cellular(fresh=False, device=None):
    """Everything the device page shows. Cached for 15 s; each failed query is reported, not fatal."""
    device = device or modems.default_id()
    if not available(device):
        return {'available': False, 'device': device, 'reason': '面板访问不到这块模组的备用 AT 口（模组未插入、型号没有备用口，或没有在模组设置里选择）'}
    cached = _cache.get(device)
    if not fresh and cached and time.time() - cached['checked_at'] < 15:
        return cached
    raw, errors = {}, []
    for name in QUERIES:
        try:
            raw[name] = at(name, device=device)
        except ModemBusy as error:
            # a scan or lpac holds the port for minutes: show what was read last instead of waiting for every query
            return {**cached, 'busy': True} if cached else {'available': False, 'device': device, 'reason': str(error) + '，稍后会自动恢复'}
        except (OSError, ModemError) as error:
            raw[name] = []
            errors.append(name + ': ' + (str(error) or type(error).__name__))
    if len(errors) == len(QUERIES):
        return {'available': False, 'device': device, 'reason': '备用 AT 口没有应答：' + errors[0].split(': ', 1)[1]}
    first = lambda name: _args(raw[name][0]) if raw[name] else []
    operator, ims, slot, temperature = first('operator'), first('ims'), first('sim_slot'), first('temperature')
    cell = parse_cell(raw['cell'])
    temps = [t for t in (_num(v) for v in temperature) if t is not None]
    scan = _num(first('scan_mode')[1]) if len(first('scan_mode')) > 1 else None
    iccid = first('iccid')[0].rstrip('F') if first('iccid') else None
    result = {
        'available': True, 'device': device, 'checked_at': time.time(), 'port': port(device),
        'network': parse_network(raw['network']),
        'operator': {'name': operator[0], 'short': operator[1]} if len(operator) > 1 else None,
        'cell': cell,
        'signal': {k: cell.get(k) for k in ('rsrp', 'rsrq', 'rssi', 'sinr')} if cell and cell.get('rat') == 'LTE' else parse_quality(raw['quality']),
        'sim': {'iccid': iccid, 'ready': first('pin')[:1] == ['READY'], 'inserted': slot[1] == '1' if len(slot) > 1 else None},
        'ims': {'enabled': ims[1] == '1', 'volte': ims[2] == '1'} if len(ims) > 2 else None,
        'scan_mode': SCAN_MODES.get(scan),
        'contexts': parse_contexts(raw['contexts'], raw['active']),
        'temperature': max(temps) if temps else None,
        'firmware': raw['firmware'][0] if raw['firmware'] else None,
        'errors': errors,
    }
    _cache[device] = result
    return result


# ---------- network selection and the data session (2.4) ----------
# Operator, radio technology and roaming stay in the modem across restarts. Scanning and selecting take up to three minutes,
# so they run as one background job per modem; the job holds the repair lock, which keeps the watchdog
# from starting a recovery while the modem is deliberately off its network.
RAT = {'auto': 0, '2g': 1, '3g': 2, '4g': 3}
ROAMING = {'off': 1, 'on': 2, 'auto': 255}
ACT = {0: '2G', 2: '3G', 7: '4G'}
STAT = {0: 'unknown', 1: 'available', 2: 'current', 3: 'forbidden'}
REGISTRATION = {0: 'idle', 1: 'home', 2: 'searching', 3: 'denied', 4: 'unknown', 5: 'roaming'}
_jobs, _scans, _selection = {}, {}, {}


def parse_operators(lines):
    """+COPS: (2,"CHINA MOBILE","CMCC","46000",7),(1,...),,(0-4),(0-2) -> the networks the modem can see."""
    return [{'plmn': plmn, 'name': name or short or plmn, 'status': STAT.get(int(stat), 'unknown'),
             'act': int(act) if act else None, 'rat': ACT.get(int(act)) if act else None}
            for stat, name, short, plmn, act in re.findall(r'\((\d),"([^"]*)","([^"]*)","(\d{5,6})"(?:,(\d))?\)', ' '.join(lines))]


def selection(device=None):
    """How the modem picks its network right now. A value that cannot be read is None."""
    def first(command, pattern):
        try:
            match = re.search(pattern, ' '.join(send(command, 4.0, device)))
            return match.groups() if match else None
        except ModemBusy:
            raise
        except (OSError, ModemError):
            return None
    cops = first('AT+COPS?', r'\+COPS: (\d)(?:,\d,"([^"]*)"(?:,(\d))?)?')
    scan = first('AT+QCFG="nwscanmode"', r'"nwscanmode",(\d+)')
    roam = first('AT+QCFG="roamservice"', r'"roamservice",(\d+)')
    lte, cs = first('AT+CEREG?', r'\+CEREG: \d,(\d)'), first('AT+CREG?', r'\+CREG: \d,(\d)')
    name = lambda table, found: next((k for k, v in table.items() if found and v == int(found[0])), None)
    try:   # the data session is the first context that is neither IMS (VoLTE) nor SOS
        data = next((c for c in parse_contexts(at('contexts', device=device), at('active', device=device)) if c['apn'].lower() not in ('ims', 'sos')), None)
    except ModemBusy:
        raise
    except (OSError, ModemError):
        data = None
    return {'mode': {'0': 'auto', '1': 'manual', '2': 'off'}.get(cops[0], 'other') if cops else None,
            'operator': cops[1] if cops else None, 'act': ACT.get(int(cops[2])) if cops and cops[2] else None,
            'rat': name(RAT, scan), 'roaming': name(ROAMING, roam),
            'registration': {'lte': REGISTRATION.get(int(lte[0])) if lte else None, 'cs': REGISTRATION.get(int(cs[0])) if cs else None},
            'data': data, 'checked_at': time.time()}


def running(device=None):
    job = _jobs.get(device or modems.default_id())
    return bool(job and job['state'] == 'running')


def network(fresh=False, device=None):
    """The network selection card: current settings, the running or last job, the last scan."""
    device = device or modems.default_id()
    if not available(device):
        return {'available': False, 'device': device, 'reason': '面板访问不到这块模组的备用 AT 口'}
    cached = _selection.get(device)
    if not running(device) and (fresh or not cached or time.time() - cached['checked_at'] > 15):
        try:
            cached = _selection[device] = selection(device)
        except ModemBusy:
            pass
    return {'available': True, 'device': device, **(cached or {}), 'job': _jobs.get(device), 'scan': _scans.get(device)}


def _start(kind, message, device, work, quiet):
    if running(device):
        raise ModemBusy('这块模组正在扫描或切换网络，请等它结束')
    hold = (modems.DATA / 'ec20-repair.lock').open('a')
    try:
        try:
            fcntl.flock(hold, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ModemBusy('自动巡检或修复等维护任务正在执行，请稍后重试') from None
        # Re-resolve under the same lock used to disable, remove or rebind a modem.
        modems.resolve(device)
        if quiet is None or quiet(device) is not True:
            raise ModemBusy('有通话或短信任务，或状态未知，暂不能调整网络')
        job = _jobs[device] = {'kind': kind, 'state': 'running', 'message': message, 'started_at': time.time(), 'finished_at': None}
    except Exception:
        hold.close()
        raise

    def run():
        try:
            job.update(message=work(), state='done')
        except (OSError, ModemError) as error:
            job.update(message=str(error) or type(error).__name__, state='failed')
        except Exception:
            job.update(message='操作失败，请检查服务日志', state='failed')
        finally:
            job['finished_at'] = time.time()
            _selection.pop(device, None)
            _cache.pop(device, None)
            hold.close()
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        _jobs.pop(device, None)
        hold.close()
        raise
    return job


def start_scan(device=None, *, quiet):
    """Ask the modem which networks it can see. It leaves its network for the one to three minutes this takes."""
    device = device or modems.default_id()

    def work():
        lines = send('AT+COPS=?', 200.0, device)
        if lines[-1:] != ['OK']:
            raise ModemError('扫描失败：' + (lines[-1] if lines else '没有应答'))
        _scans[device] = {'operators': parse_operators(lines), 'scanned_at': time.time()}
        return '扫描完成，找到 %d 个网络' % len(_scans[device]['operators'])
    return _start('scan', '正在扫描周围的网络，通常需要一到三分钟…', device, work, quiet)


def _apply(command, device):
    lines = send(command, 180.0 if 'COPS' in command or 'CGACT' in command else 8.0, device)
    if lines[-1:] != ['OK']:
        raise ModemError(lines[-1] if lines else '没有应答')


def start_data(on, device=None, *, quiet):
    """Open or close the modem's own data session. The router's wwan interface stays down and firewalled
    either way, so neither the router nor the LAN can send anything through it. Not stored: after a restart
    the modem and the network decide again whether the session is up."""
    device = device or modems.default_id()
    if not isinstance(on, bool):
        raise ValueError('请求参数不正确')

    def work():
        data = selection(device)['data']
        if not data:
            raise ModemError('读不到模组的数据连接（没有插卡，或卡还没有就绪）')
        try:
            _apply('AT+CGACT=%d,%d' % (on, data['cid']), device)
        except ModemError as error:
            raise ModemError(('模组没有建立数据连接（%s）' if on else '模组没有断开数据连接（%s）') % error) from None
        return '数据连接已建立' if on else '数据连接已断开'
    return _start('data', '正在建立数据连接…' if on else '正在断开数据连接…', device, work, quiet)


def start_select(value, device=None, *, quiet):
    """Change any of: operator ('auto', or a PLMN with an optional act), rat, roaming.
    An operator the modem cannot register on is not kept: the modem goes back to automatic selection."""
    device = device or modems.default_id()
    commands = []
    if 'rat' in value:
        if value['rat'] not in RAT:
            raise ValueError('网络制式不正确')
        commands.append('AT+QCFG="nwscanmode",%d,1' % RAT[value['rat']])
    if 'roaming' in value:
        if value['roaming'] not in ROAMING:
            raise ValueError('漫游设置不正确')
        commands.append('AT+QCFG="roamservice",%d,1' % ROAMING[value['roaming']])
    if 'operator' in value:
        plmn, act = value['operator'], value.get('act')
        if plmn == 'auto':
            commands.append('AT+COPS=0')
        elif isinstance(plmn, str) and re.fullmatch(r'\d{5,6}', plmn) and (act is None or type(act) is int and act in ACT):
            commands.append('AT+COPS=1,2,"%s"%s' % (plmn, '' if act is None else ',%d' % act))
        else:
            raise ValueError('运营商代码不正确')
    if not commands:
        raise ValueError('请求参数不正确')

    def work():
        for command in commands:
            try:
                _apply(command, device)
            except ModemError as error:
                if not command.startswith('AT+COPS=1'):
                    raise ModemError('模组没有接受设置（%s）' % error) from None
                try:
                    _apply('AT+COPS=0', device)
                except ModemError:
                    raise ModemError('没有注册上所选的运营商（%s）；恢复自动选网也没有成功，请再点一次“恢复自动”' % error) from None
                raise ModemError('没有注册上所选的运营商（%s），已恢复自动选网' % error) from None
        return '设置已写入模组'
    return _start('select', '正在写入设置并等待模组重新驻网，最长三分钟…', device, work, quiet)


# ---------- AT console (2.4) ----------
# Commands the console does not send: power off, firmware download, factory reset, identity or calibration
# writes, SIM locks, USB mode changes (they could bring up a network interface the firewall does not
# cover), and commands that leave the port waiting for typed input.
REFUSED = {'QPOWD', 'EGMR', 'QPRTPARA', 'QFASTBOOT', 'QDOWNLOAD', 'QFOTADL', 'QFUPL', 'QFDWL', 'QNVW', 'QNVFW', 'QNVFD',
           'CLCK', 'CPWD', 'CMGS', 'CMGW', 'CGDATA'}


def check(text):
    """Check one console command. Returns (command, readonly); readonly commands may be sent during a call."""
    text = text.strip() if isinstance(text, str) else ''
    if not re.fullmatch(r'(?i)AT[\x20-\x7e]{0,200}', text):
        raise ValueError('请输入一条以 AT 开头的命令（最长 200 个字符）')
    norm = text.replace(' ', '').upper()
    name = re.match(r'AT\+([A-Z0-9]+)', norm)
    if ';' in norm or not (name or re.fullmatch(r'AT(I\d{0,2}|&V)?', norm)):
        raise ValueError('控制台一次只执行一条 AT+ 开头的命令（另外支持 AT、ATI、AT&V）')
    if name and (name[1] in REFUSED or re.search(r'\+QCFG="(USBNET|USBCFG)",', norm)):
        raise ValueError('控制台不执行这条命令：它会关机、刷机、恢复出厂、改写模组标识、改变 USB 模式，或让串口停在等待输入的状态')
    if name and name[1] == 'COPS' and norm != 'AT+COPS?':
        raise ValueError('扫描和选网最长需要三分钟，请使用“选择网络”')
    return text, not name or bool(re.fullmatch(r'AT\+[A-Z0-9]+\?', norm))


def console(text, timeout=10, device=None):
    """Send one command for the administrator and return what the modem answered."""
    text, _ = check(text)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 45:
        raise ValueError('超时时间应在 1 到 45 秒之间')
    if not available(device):
        raise ModemError('面板访问不到这块模组的备用 AT 口')
    started = time.monotonic()
    try:
        lines = send(text, float(timeout), device)
    except ModemBusy:
        raise
    except (OSError, ModemError) as error:
        try:   # ESC leaves a text prompt the modem may be waiting in, so the next query is not swallowed by it
            fd = os.open(port(device), os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                os.write(fd, b'\x1b')
            finally:
                os.close(fd)
        except (OSError, TypeError):
            pass
        raise ModemError(str(error) if isinstance(error, ModemError) else '备用 AT 口打不开（模组可能正在重启）') from None
    return {'command': text, 'lines': lines, 'ok': lines[-1:] == ['OK'], 'ms': round((time.monotonic() - started) * 1000)}


def reboot(device):
    """The caller holds the repair lock and has checked this modem's call and SMS queues."""
    device = modems.resolve(device)
    if not available(device):
        raise ModemError('没有可用的备用 AT 口，无法重启模组')
    if send('AT+CFUN=1,1', 8.0, device)[-1:] != ['OK']:
        raise ModemError('模组未确认重启')


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != 'reboot' or not modems.MODEM_ID.fullmatch(sys.argv[2]):
        sys.exit('usage: modem.py reboot <device>')
    try:
        reboot(sys.argv[2])
    except (OSError, ValueError, ModemError) as error:
        sys.exit(str(error))
