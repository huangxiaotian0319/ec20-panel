"""eSIM (eUICC) profile management through lpac on the modem's spare AT port.

Works only when the card in the modem is an eUICC (removable eSIM card or embedded chip).
lpac talks to the card with AT+CCHO/CGLA/CCHC; the EC20 answers those on its second AT port,
so the port chan_quectel uses is left alone. Developed against lpac's documented JSON output and
a simulator: it has not been run against a real eUICC.
"""
import json
import os
import re
import shutil
import subprocess
import time

import modem

LPAC = [shutil.which('lpac')] if shutil.which('lpac') else None
ICCID = re.compile(r'[0-9]{18,22}F?')
ACTIVATION = re.compile(r'LPA:1\$[A-Za-z0-9.\-]{3,128}\$[A-Za-z0-9\-]{0,128}(\$[A-Za-z0-9.\-]{0,64}){0,2}')
MESSAGES = {
    'euicc_init': '没有检测到 eUICC：当前插入的不是 eSIM 卡，或卡片不能通过 AT 口访问',
    'es10c_enable_profile': '启用失败：eUICC 拒绝了操作',
    'es10c_disable_profile': '停用失败：eUICC 拒绝了操作',
    'es10c_delete_profile': '删除失败：已启用的配置需要先停用',
}
_cache = None
_cache_at = 0.0


class EsimError(Exception):
    pass


def run(args, timeout=45):
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': '/tmp', 'LPAC_APDU': 'at', 'LPAC_APDU_AT_DEVICE': modem.PORT, 'LPAC_HTTP': 'curl'}
    with modem.LOCK:
        try:
            done = subprocess.run(LPAC + args, capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            raise EsimError('操作超时，eUICC 没有应答') from None
    payload = None
    for line in done.stdout.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get('type') == 'lpa' and isinstance(item.get('payload'), dict):
            payload = item['payload']
    if payload is None:
        raise EsimError('lpac 没有返回结果')
    if payload.get('code') != 0:
        message, data = str(payload.get('message') or '未知错误'), payload.get('data')
        raise EsimError(MESSAGES.get(message) or message + ('：' + str(data) if data else ''))
    return payload.get('data')


def _supported():
    if not LPAC:
        return '镜像内没有 lpac'
    if not modem.available():
        return '容器内没有备用 AT 口 ' + modem.PORT
    return None


def status(fresh=False):
    global _cache, _cache_at
    reason = _supported()
    if reason:
        return {'supported': False, 'reason': reason}
    if not fresh and _cache and time.time() - _cache_at < 20:
        return _cache
    result = {'supported': True, 'present': False, 'checked_at': time.time(), 'profiles': [], 'notifications': []}
    try:
        chip = run(['chip', 'info'])
        info = chip.get('EUICCInfo2') or {}
        result.update({
            'present': True, 'eid': chip.get('eidValue'),
            'default_smdp': (chip.get('EuiccConfiguredAddresses') or {}).get('defaultDpAddress'),
            'free_memory': (info.get('extCardResource') or {}).get('freeNonVolatileMemory'),
            'firmware': info.get('euiccFirmwareVer'), 'sgp22': info.get('svn'),
        })
        result['profiles'] = [{
            'iccid': p.get('iccid'), 'state': str(p.get('profileState') or '').lower(), 'nickname': p.get('profileNickname'),
            'provider': p.get('serviceProviderName'), 'name': p.get('profileName'), 'cls': p.get('profileClass'),
        } for p in run(['profile', 'list']) or []]
        result['notifications'] = [{
            'seq': n.get('seqNumber'), 'operation': n.get('profileManagementOperation'),
            'address': n.get('notificationAddress'), 'iccid': n.get('iccid'),
        } for n in run(['notification', 'list']) or []]
    except EsimError as error:
        result['message'] = str(error)
    _cache, _cache_at = result, time.time()
    return result


def _iccid(value):
    if not isinstance(value, str) or not ICCID.fullmatch(value):
        raise ValueError('ICCID 格式不正确')
    return value


def profile(action, iccid, nickname=None):
    global _cache
    iccid = _iccid(iccid)
    if action == 'nickname':
        if not isinstance(nickname, str) or len(nickname.encode()) > 64 or any(ord(ch) < 32 for ch in nickname):
            raise ValueError('备注名最长 64 字节，不能包含控制字符')
        args = ['profile', 'nickname', iccid, nickname]
    elif action in ('enable', 'disable', 'delete'):
        args = ['profile', action, iccid]
    else:
        raise ValueError('请求参数不正确')
    _cache = None
    run(args)
    return {'ok': True, 'action': action, 'iccid': iccid}


def download(activation, confirmation=None):
    global _cache
    if not isinstance(activation, str) or not ACTIVATION.fullmatch(activation.strip()):
        raise ValueError('激活码格式不正确，应为 LPA:1$服务器地址$匹配码')
    args = ['profile', 'download', '-a', activation.strip()]
    if confirmation:
        if not isinstance(confirmation, str) or not re.fullmatch(r'[\x21-\x7e]{1,64}', confirmation):
            raise ValueError('确认码格式不正确')
        args += ['-c', confirmation]
    _cache = None
    run(args, timeout=180)
    return {'ok': True}


def notifications(action, seq=None):
    global _cache
    if action not in ('process', 'remove') or (seq is not None and (type(seq) is not int or not 0 <= seq < 2 ** 31)):
        raise ValueError('请求参数不正确')
    args = ['notification', action] + (['-r'] if action == 'process' else []) + (['-a'] if seq is None else [str(seq)])
    _cache = None
    run(args, timeout=120)
    return {'ok': True}
