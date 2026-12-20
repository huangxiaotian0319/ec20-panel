"""The modems this gateway manages: registry, USB discovery and the device nodes they are reached through.

Every modem has an id (quectel0, quectel1, ...) that Asterisk uses as its device name, and is bound to a
USB port of the router (the sysfs name of the device, such as 1-4). The serial ports of a modem get stable
names under /dev/ec20 (quectel0-data, quectel0-audio, quectel0-side) whatever ttyUSB numbers the kernel
hands out, so the Asterisk configuration never changes when modems re-enumerate.

Discovery only reads sysfs. A port is never opened here, so USB serial adapters that are not modems
(consoles, Zigbee sticks) are left alone.
"""
import json
import os
import re
import stat
import threading
from pathlib import Path

DATA = Path('/var/lib/asterisk/db')
SYS = Path('/sys')
DEV = Path('/dev')
NODES = Path('/dev/ec20')
LIMIT = 8
ROLES = ('data', 'audio', 'side')
# Interface numbers of the AT port chan_quectel uses, the PCM audio port and a spare AT port.
# The first two rows are the device table of the chan_quectel build in the Dockerfile.
KNOWN = {
    '2c7c:0125': {'model': 'Quectel EC20 / EC25', 'data': 2, 'audio': 1, 'side': 3},
    '1e0e:9001': {'model': 'SIMCom SIM7600', 'data': 2, 'audio': 4, 'side': None},
}
USB_PATH = re.compile(r'[0-9]+-[0-9]+(\.[0-9]+)*')
MODEM_ID = re.compile(r'quectel[0-9]')
_lock = threading.RLock()


def _mknod(path, major, minor):
    os.mknod(path, stat.S_IFCHR | 0o660, os.makedev(major, minor))


MAKE_NODE = _mknod  # replaced in tests and in the simulator, where there are no real devices
IS_DEVICE = lambda path: path.is_char_device()


def _read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ''


def discover():
    """USB devices with serial ports, by USB port: {'1-4': {vid, pid, product, model, known, ports: {2: {'tty', 'dev'}}}}."""
    found = {}
    try:
        names = sorted(os.listdir(SYS / 'bus/usb-serial/devices'))
    except OSError:
        return found
    for name in names:
        real = Path(os.path.realpath(SYS / 'bus/usb-serial/devices' / name))
        interface, device = real.parent, real.parent.parent
        usb = device.name
        number, dev = _read(interface / 'bInterfaceNumber'), _read(SYS / 'class/tty' / name / 'dev')
        if not USB_PATH.fullmatch(usb) or not re.fullmatch(r'[0-9a-fA-F]{1,2}', number) or not re.fullmatch(r'[0-9]+:[0-9]+', dev):
            continue
        entry = found.get(usb)
        if entry is None:
            key = (_read(device / 'idVendor') + ':' + _read(device / 'idProduct')).lower()
            known = KNOWN.get(key)
            entry = found[usb] = {'usb': usb, 'vid': key.split(':')[0], 'pid': key.split(':')[1], 'product': _read(device / 'product')[:60],
                                  'manufacturer': _read(device / 'manufacturer')[:60], 'model': known['model'] if known else None,
                                  'known': bool(known), 'ports': {}}
        major, minor = dev.split(':')
        entry['ports'][int(number, 16)] = {'tty': name, 'dev': (int(major), int(minor))}
    # Something with fewer than three serial ports is not a modem this driver can use, unless it is a known model.
    return {usb: d for usb, d in found.items() if d['known'] or len(d['ports']) >= 3}


def suggestion(device):
    known = KNOWN.get(device['vid'] + ':' + device['pid'])
    return {role: known[role] for role in ROLES} if known else {role: None for role in ROLES}


def _path():
    return DATA / 'panel-modems.json'


def _clean(item):
    return {'id': item['id'], 'name': item.get('name') or '', 'usb': item.get('usb'), 'enabled': item.get('enabled', True) is not False,
            'data': item.get('data'), 'audio': item.get('audio'), 'side': item.get('side'), 'ring': item.get('ring')}


def load():
    """Configured modems, the default one first. A new installation starts with quectel0, bound to the first modem found."""
    with _lock:
        try:
            items = json.loads(_path().read_text())
        except FileNotFoundError:
            if (DATA / 'panel-modems.list').exists():
                raise ValueError('模组配置丢失，请先恢复配置') from None
            items = [{'id': 'quectel0'}]
        # A damaged registry is not a fresh installation: never guess the outbound line.
        if not isinstance(items, list) or not items or len(items) > LIMIT:
            raise ValueError('模组配置格式不正确')
        seen, bound = set(), set()
        for item in items:
            if not isinstance(item, dict) or not MODEM_ID.fullmatch(str(item.get('id'))) or not isinstance(item.get('enabled', True), bool):
                raise ValueError('模组配置格式不正确')
            usb = item.get('usb')
            if item['id'] in seen or (usb is not None and (not USB_PATH.fullmatch(str(usb)) or usb in bound)):
                raise ValueError('模组编号或 USB 口配置不正确')
            seen.add(item['id'])
            bound.add(usb)
        return [_clean(i) for i in items]


def save(items):
    with _lock:
        items = [_clean(i) for i in items]
        tmp = _path().with_suffix('.tmp')
        tmp.write_text(json.dumps(items, ensure_ascii=False))
        tmp.chmod(0o600)
        tmp.replace(_path())
        # for the host watchdog, which is a shell script: id, USB port, data and audio interface, name
        lines = ['%s %s %s %s %s' % (m['id'], m['usb'] or '-', '-' if m['data'] is None else m['data'], '-' if m['audio'] is None else m['audio'], label(m, items))
                 for m in items if m['enabled']]
        tmp = (DATA / 'panel-modems.list').with_suffix('.tmp')
        tmp.write_text(''.join(line + '\n' for line in lines))
        tmp.chmod(0o600)
        tmp.replace(DATA / 'panel-modems.list')


def enabled(items=None):
    return [m for m in (load() if items is None else items) if m['enabled']]


def ids(items=None):
    return [m['id'] for m in enabled(items)]


def default_id(items=None):
    active = ids(items)
    return active[0] if active else 'quectel0'


def get(ident, items=None):
    return next((m for m in (load() if items is None else items) if m['id'] == ident), None)


def resolve(ident=None):
    """The id to act on: the given one when it is an enabled modem, the default modem when none is given."""
    active = ids()
    if ident in (None, '') and active:
        return active[0]
    if not isinstance(ident, str) or ident not in active:
        raise ValueError('模组不存在或已停用')
    return ident


def label(modem, items=None):
    """Display name: the name the user gave, else 模组 1, 模组 2 ... by id."""
    if isinstance(modem, str):
        modem = get(modem, items) or {'id': modem, 'name': ''}
    return modem.get('name') or '模组 ' + str(int(modem['id'][7:]) + 1)


def multiple():
    return len(load()) > 1


def node(ident, role):
    return str(NODES / (ident + '-' + role))


def _present(ident, role):
    return os.path.exists(node(ident, role))


def side_port(ident):
    return node(ident, 'side') if _present(ident, 'side') else None


def _place(path, port):
    """A device node for the port at `path`; a link to the container's own ttyUSB node when nodes cannot be made."""
    tmp = path.with_name(path.name + '.new')
    try:
        tmp.unlink()
    except OSError:
        pass
    try:
        MAKE_NODE(tmp, *port['dev'])
    except PermissionError:
        # no CAP_MKNOD (compose file from before 2.3): usable only for ports mapped into the container
        if not IS_DEVICE(DEV / port['tty']):
            raise
        tmp.symlink_to(DEV / port['tty'])
    os.replace(tmp, path)


def _current(path):
    """What a node stands for: device numbers, the target of a link, or (simulator) the text of a placeholder file."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return os.readlink(path)
        if stat.S_ISCHR(info.st_mode):
            return (os.major(info.st_rdev), os.minor(info.st_rdev))
        return path.read_text()
    except OSError:
        return None


def sync():
    """Bring bindings and device nodes in line with what is plugged in. Returns (modems, discovered, changed)."""
    with _lock:
        items, found, changed = load(), discover(), False
        bound = {m['usb'] for m in items if m['usb']}
        free = [d for usb, d in sorted(found.items()) if d['known'] and usb not in bound]
        # A gateway with one modem follows it to whichever port it is plugged into.
        if len(items) == 1 and items[0]['usb'] and items[0]['usb'] not in found and len(free) == 1:
            items[0].update(usb=None, data=None, audio=None, side=None)
        for modem in items:
            if modem['usb'] is None and free:
                device = free.pop(0)
                modem.update(usb=device['usb'], **suggestion(device))
                changed = True
        if changed or not _path().exists() or not (DATA / 'panel-modems.list').exists():
            save(items)
        wanted = {}
        for modem in items:
            device = found.get(modem['usb']) if modem['enabled'] else None
            for role in ROLES:
                port = device and modem[role] is not None and device['ports'].get(modem[role])
                if port:
                    wanted[modem['id'] + '-' + role] = port
        try:
            NODES.mkdir(exist_ok=True)
            for name in os.listdir(NODES):
                if name not in wanted:
                    os.unlink(NODES / name)
            for name, port in wanted.items():
                if _current(NODES / name) not in (port['dev'], str(DEV / port['tty']), '%d:%d' % port['dev']):
                    try:
                        _place(NODES / name, port)
                    except OSError:
                        pass
        except OSError:
            pass
        return items, found, changed


def view(items=None, found=None):
    """Configured modems with what is plugged in, and the modems that are plugged in but not configured."""
    if items is None or found is None:
        items, found, _ = sync()
    default, rows = default_id(items), []
    for modem in items:
        device = found.get(modem['usb'])
        ports = {role: bool(device and modem[role] is not None and modem[role] in device['ports'] and _present(modem['id'], role)) for role in ROLES}
        problem = None
        if not modem['enabled']:
            pass
        elif modem['usb'] is None:
            problem = '还没有检测到可用的模组，插入后会自动绑定'
        elif not device:
            problem = 'USB 口 ' + modem['usb'] + ' 上没有检测到模组'
        elif not (ports['data'] and ports['audio']):
            problem = '模组已插入，但面板无法访问它的串口（检查端口设置，或 compose.yaml 是否为 2.3 版本）'
        rows.append({**modem, 'label': label(modem, items), 'default': modem['id'] == default, 'plugged': bool(device), 'ports': ports,
                     'present': ports['data'] and ports['audio'], 'model': device['model'] if device else None,
                     'usb_id': device['vid'] + ':' + device['pid'] if device else None, 'interfaces': sorted(device['ports']) if device else [],
                     'problem': problem})
    bound = {m['usb'] for m in items if m['usb']}
    detected = [{'usb': usb, 'usb_id': d['vid'] + ':' + d['pid'], 'model': d['model'], 'known': d['known'], 'product': d['product'],
                 'interfaces': sorted(d['ports']), 'suggestion': suggestion(d)} for usb, d in sorted(found.items()) if usb not in bound]
    return {'modems': rows, 'detected': detected, 'limit': LIMIT}


def _name(value):
    if not isinstance(value, str) or len(value.strip()) > 20 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError('名称最长 20 个字符，不能包含控制字符')
    return value.strip()


def _ports(value, interfaces):
    ports = {}
    for role in ROLES:
        number = value.get(role)
        if number is None and role == 'side':
            ports[role] = None
            continue
        if type(number) is not int or number not in interfaces:
            raise ValueError('请为 AT 口和音频口各选择一个该模组的串口')
        ports[role] = number
    if len({v for v in ports.values() if v is not None}) != len([v for v in ports.values() if v is not None]):
        raise ValueError('AT 口、音频口和备用 AT 口不能是同一个串口')
    return ports


def _ring(value, extensions):
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(n, str) for n in value):
        raise ValueError('响铃分机设置不正确')
    return sorted({n for n in value if n in extensions})


def add(value, extensions=(), avoid=()):
    """Configure a detected modem without reusing an id still referenced by another line or its history."""
    with _lock:
        items, found, _ = sync()
        usb = value.get('usb')
        device = found.get(usb) if isinstance(usb, str) else None
        if not device or any(m['usb'] == usb for m in items):
            raise ValueError('没有在这个 USB 口上检测到未配置的模组')
        if len(items) >= LIMIT:
            raise ValueError('最多管理 %d 个模组' % LIMIT)
        chosen = {**suggestion(device), **{role: value[role] for role in ROLES if role in value}}
        used = set(avoid) | {m['id'] for m in items}
        ident = next((i for i in ('quectel%d' % n for n in range(10)) if i not in used), None)
        if ident is None:
            raise ValueError('没有可用的模组编号，已保留历史记录的编号不能分配给新模组')
        modem = _clean({'id': ident, 'name': _name(value.get('name', '')), 'usb': usb, 'enabled': True, 'ring': _ring(value.get('ring'), extensions),
                        **_ports(chosen, device['ports'])})
        save(items + [modem])
        sync()
        return modem


def update(value, extensions=()):
    """Change name, ring list, enabled state, default, ports or the USB port of a configured modem. Returns (entry, restart)
    where restart tells whether the telephony driver has to reload its devices."""
    with _lock:
        items, found, _ = sync()
        modem = get(value.get('id'), items)
        if not modem:
            raise ValueError('模组不存在')
        before = dict(modem)
        if 'name' in value:
            modem['name'] = _name(value['name'])
        if 'ring' in value:
            modem['ring'] = _ring(value['ring'], extensions)
        if 'enabled' in value:
            if not isinstance(value['enabled'], bool):
                raise ValueError('请求参数不正确')
            if not value['enabled'] and len(enabled(items)) == 1 and modem['enabled']:
                raise ValueError('至少要保留一个启用的模组')
            modem['enabled'] = value['enabled']
        if 'default' in value:
            # the default modem is the first enabled one: requests that name no modem, and extensions without a line of their own, use it
            if value['default'] is not True or not modem['enabled']:
                raise ValueError('只有启用的模组可以设为默认')
            items.remove(modem)
            items.insert(0, modem)
        if 'usb' in value and value['usb'] != modem['usb']:
            device = found.get(value['usb']) if isinstance(value['usb'], str) else None
            if not device or any(m['usb'] == value['usb'] for m in items):
                raise ValueError('没有在这个 USB 口上检测到未配置的模组')
            modem.update(usb=device['usb'], **suggestion(device))
        if any(role in value for role in ROLES):
            device = found.get(modem['usb'])
            if not device:
                raise ValueError('模组没有插入，不能修改端口')
            modem.update(_ports({**{role: modem[role] for role in ROLES}, **{role: value[role] for role in ROLES if role in value}}, device['ports']))
        save(items)
        sync()
        return modem, any(before[key] != modem[key] for key in ('enabled', 'usb', 'data', 'audio'))


def remove(ident):
    with _lock:
        items = load()
        modem = get(ident, items)
        if not modem:
            raise ValueError('模组不存在')
        remaining = [m for m in items if m['id'] != ident]
        if not enabled(remaining):
            raise ValueError('至少要保留一个启用的模组')
        save(remaining)
        sync()
        return modem
