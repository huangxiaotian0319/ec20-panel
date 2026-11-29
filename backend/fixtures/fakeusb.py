"""A made-up sysfs tree and device directory for modems.py, for the tests and the simulator.

plug(root, '1-4') creates what the kernel shows for an EC20 on USB port 1-4; unplug() removes it again.
Device "nodes" are small text files holding major:minor (see use()).
"""
import os
import shutil
from pathlib import Path

EC20 = {'vid': '2c7c', 'pid': '0125', 'product': 'Android', 'manufacturer': 'Android', 'interfaces': (0, 1, 2, 3)}
SIM7600 = {'vid': '1e0e', 'pid': '9001', 'product': 'SimTech, Incorporated', 'manufacturer': 'SimTech, Incorporated', 'interfaces': (0, 1, 2, 3, 4)}
UNKNOWN = {'vid': '05c6', 'pid': '9025', 'product': 'Some LTE modem', 'manufacturer': 'Acme', 'interfaces': (0, 1, 2, 3)}
ADAPTER = {'vid': '1a86', 'pid': '7523', 'product': 'USB Serial', 'manufacturer': '', 'interfaces': (0,)}


def use(modems, root):
    """Point modems.py at a tree under `root` and let it write placeholder files instead of device nodes."""
    root = Path(root)
    for name in ('sys/bus/usb-serial/devices', 'sys/class/tty', 'sys/devices/usb1', 'dev', 'data'):
        (root / name).mkdir(parents=True, exist_ok=True)
    modems.SYS, modems.DEV, modems.NODES = root / 'sys', root / 'dev', root / 'dev' / 'ec20'
    modems.MAKE_NODE = lambda path, major, minor: Path(path).write_text('%d:%d' % (major, minor))
    return root


def plug(root, usb, kind=EC20, first=None):
    """Attach a device to USB port `usb`. Its ports get the lowest free ttyUSB numbers (or start at `first`)."""
    root = Path(root)
    taken = {int(n[6:]) for n in os.listdir(root / 'sys/class/tty')}
    number = first if first is not None else 0
    device = root / 'sys/devices/usb1' / usb
    device.mkdir(parents=True)
    for key, value in (('idVendor', kind['vid']), ('idProduct', kind['pid']), ('product', kind['product']), ('manufacturer', kind['manufacturer'])):
        (device / key).write_text(value + '\n')
    names = []
    for interface in kind['interfaces']:
        while number in taken:
            number += 1
        taken.add(number)
        name = 'ttyUSB%d' % number
        port = device / ('%s:1.%d' % (usb, interface))
        (port / name).mkdir(parents=True)
        (port / 'bInterfaceNumber').write_text('%02x\n' % interface)
        (root / 'sys/class/tty' / name).mkdir()
        (root / 'sys/class/tty' / name / 'dev').write_text('188:%d\n' % number)
        os.symlink(os.path.relpath(port / name, root / 'sys/bus/usb-serial/devices'), root / 'sys/bus/usb-serial/devices' / name)
        names.append(name)
    return names


def unplug(root, usb):
    root = Path(root)
    device = root / 'sys/devices/usb1' / usb
    for port in device.iterdir():
        if port.is_dir():
            for name in os.listdir(port):
                if name.startswith('ttyUSB'):
                    os.unlink(root / 'sys/bus/usb-serial/devices' / name)
                    shutil.rmtree(root / 'sys/class/tty' / name)
    shutil.rmtree(device)
