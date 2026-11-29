"""Read-only cellular details from the modem's spare AT port.

chan_quectel owns the main AT port. Its command queue cannot be used for queries: it logs every
answer, and a reply it cannot frame (AT+QTEMP on the EC20) makes it time out and reconnect the
modem. Quectel modems expose a second AT port (ttyUSB3 on the EC20/EC25); queries sent there
never reach the driver. Only the commands in QUERIES can be sent, all of them reads.
Every function takes the id of the modem; without one the default modem is meant.
"""
import modems
import os
import re
import select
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
_cache = {}


class ModemError(Exception):
    pass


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
    command = QUERIES[name]
    busy = lock(device)
    if not busy.acquire(timeout=5):
        raise ModemError('备用 AT 口正被其他操作占用')
    try:
        text = exchange(command, timeout, device)
    finally:
        busy.release()
    lines = [line.strip() for line in text.replace('\r', '\n').split('\n') if line.strip()]
    if lines and lines[0] == command:
        lines = lines[1:]
    if not lines or lines[-1] != 'OK':
        raise ModemError(lines[-1] if lines else '空应答')
    return lines[:-1]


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
