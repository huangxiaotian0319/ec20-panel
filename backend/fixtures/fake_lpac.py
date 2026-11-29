#!/usr/bin/env python3
"""Stand-in for the lpac CLI (output shapes from lpac v2.3 docs/USAGE.md) for the dev server and tests.

Usage: fake_lpac.py --state <json file> <lpac arguments...>
The state file holds the simulated eUICC; {"euicc": false} simulates an ordinary SIM card.
"""
import json
import os
import sys


def out(code, message, data):
    print(json.dumps({'type': 'lpa', 'payload': {'code': code, 'message': message, 'data': data}}))
    sys.exit(0)


def main():
    # one simulated card per modem: {suffix} in the path is empty for the first modem and -<id> for the others
    modem = os.environ.get('EC20_MODEM', '')
    path, args = sys.argv[2].replace('{suffix}', '' if modem in ('', 'quectel0') else '-' + modem), sys.argv[3:]
    try:
        state = json.load(open(path))
    except (OSError, ValueError):
        state = {'euicc': False}
    if not state.get('euicc'):
        out(-1, 'euicc_init', '')
    profiles, notes = state['profiles'], state['notifications']

    def save():
        json.dump(state, open(path, 'w'), ensure_ascii=False)

    def note(operation, profile):
        state['seq'] += 1
        notes.append({'seqNumber': state['seq'], 'profileManagementOperation': operation,
                      'notificationAddress': profile.get('smdp', 'rsp.example.com'), 'iccid': profile['iccid']})

    def find(iccid):
        return next((p for p in profiles if p['iccid'] == iccid), None)

    public = lambda p: {k: v for k, v in p.items() if k != 'smdp'}
    if args[:2] == ['chip', 'info']:
        out(0, 'success', {'eidValue': state['eid'], 'EuiccConfiguredAddresses': {'defaultDpAddress': None, 'rootDsAddress': 'testrootsmds.example.com'},
                           'EUICCInfo2': {'profileVersion': '2.1.0', 'svn': '2.2.0', 'euiccFirmwareVer': '4.6.0',
                                          'extCardResource': {'installedApplication': len(profiles), 'freeNonVolatileMemory': 291666 - 30000 * len(profiles), 'freeVolatileMemory': 5970}}})
    if args[:2] == ['profile', 'list']:
        out(0, 'success', [public(p) for p in profiles])
    if args[:1] == ['profile'] and len(args) >= 3 and args[1] in ('enable', 'disable', 'delete', 'nickname'):
        target = find(args[2])
        if not target:
            out(-1, 'es10c_%s_profile' % args[1], 'iccid or aid not found')
        if args[1] == 'enable':
            if target['profileState'] == 'enabled':
                out(-1, 'es10c_enable_profile', 'profile not in disabled state')
            for p in profiles:
                if p['profileState'] == 'enabled':
                    p['profileState'] = 'disabled'
                    note('disable', p)
            target['profileState'] = 'enabled'
            note('enable', target)
        elif args[1] == 'disable':
            if target['profileState'] != 'enabled':
                out(-1, 'es10c_disable_profile', 'profile not in enabled state')
            target['profileState'] = 'disabled'
            note('disable', target)
        elif args[1] == 'delete':
            if target['profileState'] == 'enabled':
                out(-1, 'es10c_delete_profile', 'profile not in disabled state')
            profiles.remove(target)
            note('delete', target)
        else:
            target['profileNickname'] = args[3] if len(args) > 3 else None
        save()
        out(0, 'success', None)
    if args[:2] == ['profile', 'download']:
        code = args[args.index('-a') + 1] if '-a' in args else ''
        parts = code.split('$')
        if len(parts) < 3 or 'invalid' in code:
            out(-1, 'es9p_authenticate_client', {'subjectCode': '8.2.6', 'reasonCode': '3.8', 'message': 'Refused'})
        for step in ('es10b_get_euicc_challenge_and_info', 'es9p_initiate_authentication', 'es10b_authenticate_server', 'es9p_get_bound_profile_package', 'es10b_load_bound_profile_package'):
            print(json.dumps({'type': 'progress', 'payload': {'code': 0, 'message': step, 'data': None}}))
        state['next'] += 1
        new = {'iccid': '8988247000%010d' % state['next'], 'isdpAid': 'A0000005591010FFFFFFFF89000%05d' % (state['next'] * 100),
               'profileState': 'disabled', 'profileNickname': None, 'serviceProviderName': 'Demo Mobile',
               'profileName': 'Demo eSIM ' + parts[2][:8], 'iconType': 'none', 'icon': None, 'profileClass': 'operational', 'smdp': parts[1]}
        profiles.append(new)
        note('install', new)
        save()
        out(0, 'success', None)
    if args[:2] == ['notification', 'list']:
        out(0, 'success', notes)
    if args[:1] == ['notification'] and len(args) >= 2 and args[1] in ('process', 'remove'):
        rest = [a for a in args[2:] if a != '-r']
        everything = '-a' in rest
        chosen = [n for n in notes if everything or str(n['seqNumber']) in rest]
        if not chosen and not everything:
            out(-1, 'es10b_retrieve_notifications_list', 'not found')
        if args[1] == 'remove' or '-r' in args:
            state['notifications'] = [n for n in notes if n not in chosen]
        save()
        out(0, 'success', None)
    out(-1, 'usage', 'unsupported arguments')


if __name__ == '__main__':
    main()
