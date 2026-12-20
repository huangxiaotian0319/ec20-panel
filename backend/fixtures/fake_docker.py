#!/usr/bin/env python3
"""Stand-in for the docker CLI in the watchdog tests.

Answers what watchdog.sh asks from a JSON description of the gateway ($WD_WORLD) and appends every
action it is asked to perform to $WD_LOG (one JSON object per line). Journal calls run the real
eventlog.py against the test's data directory.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent


def log(**entry):
    with open(os.environ['WD_LOG'], 'a') as out:
        out.write(json.dumps(entry, ensure_ascii=False) + '\n')


def device_state(name, d):
    text = (FIXTURES / 'device-state.txt').read_text()
    for key, value in (('Device', name), ('State', d.get('state', 'Free')), ('Voice', d.get('voice', 'Yes')), ('SMS', d.get('sms', 'Yes')),
                       ('GSM Registration Status', d.get('registration', 'Registered, home network')),
                       ('Tasks in queue', str(d.get('tasks', 0))), ('Commands in queue', str(d.get('commands', 0))),
                       ('Calls/Channels', str(d.get('calls', 0)))):
        text = re.sub(r'(?m)^(\s*' + re.escape(key) + r'\s*:\s*).*$', lambda m: m.group(1) + value, text, count=1)
    return text


def asterisk(world, command):
    if not world.get('cli_ok', True):
        return 1
    devices, channels = world.get('devices', {}), world.get('channels', [])
    if command.startswith('quectel show device state '):
        name = command.rsplit(' ', 1)[1]
        print(device_state(name, devices[name]) if name in devices else 'Device %s not found' % name)
    elif command == 'core show channels count':
        print('%d active channel%s' % (len(channels), '' if len(channels) == 1 else 's'))
    elif command == 'core show channels concise':
        print('\n'.join(channels))
    else:
        log(kind='cli', command=command)
    return 0


def python(world, args):
    script, rest = args[0], args[1:]
    if script == '/opt/ec20-panel/modem.py' and rest[:1] == ['reboot']:
        log(kind='reboot', device=rest[1])
        return 0 if world['devices'][rest[1]].get('spare', True) else 1
    if script.endswith('eventlog.py'):
        log(kind='journal', path=script, args=rest)
        env = {**os.environ, 'EC20_EVENT_DATA': os.environ['WD_DATA'], 'PYTHONDONTWRITEBYTECODE': '1'}
        return subprocess.run([sys.executable, os.path.join(os.environ['WD_BACKEND'], 'eventlog.py')] + rest, env=env).returncode
    if script.endswith('watchdog-notify.py'):
        if rest[:1] == ['enqueue']:
            log(kind='notify', id=rest[1], title=rest[2], body=rest[3])
        return 0 if world.get('notify_ok', True) else 1
    return 2


def main(argv):
    world = json.loads(Path(os.environ['WD_WORLD']).read_text())
    if argv[:1] == ['inspect']:
        if world.get('running') is None:
            return 1
        print('true' if world['running'] else 'false')
        return 0
    if argv[:1] == ['restart']:
        log(kind='restart', container=argv[1])
        return 0
    if argv[:1] in (['exec'], ['run']):
        log(kind='via', how=argv[0]) if 'python3' in argv else None
        if 'asterisk' in argv and '-rx' in argv:
            return asterisk(world, argv[argv.index('-rx') + 1])
        if 'python3' in argv:
            return python(world, argv[argv.index('python3') + 1:])
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
