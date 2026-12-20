import eventlog
import fcntl
import modem
import modems
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid

DATA = Path('/var/lib/asterisk/db')
CLI = None
SMS = None
_cache = {}  # modem id -> (probe, time)
_cache_lock = threading.Lock()
_job_lock = threading.Lock()


def configure(cli, sms):
    global CLI, SMS
    CLI, SMS = cli, sms


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_json(path, value):
    temp = path.with_suffix('.tmp')
    with temp.open('w') as out:
        os.chmod(temp, 0o600)
        json.dump(value, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


def fields(text):
    result = {}
    for line in text.splitlines():
        key, sep, value = line.partition(':')
        if sep:
            key = key.strip()
            result[key] = value.strip() if key not in result else ''
    return result


def number(value):
    return int(value) if isinstance(value, str) and value.isdigit() else None


def recoveries_path(device):
    """Recovery history of a modem (shared with the host watchdog). The first modem keeps the file name it always had."""
    return DATA / ('watchdog-recoveries' if device == 'quectel0' else 'watchdog-recoveries-' + device)


def own_channels(text, active, device):
    """A truncated, duplicated or failed second CLI read cannot establish which modem is idle."""
    names = set()
    for line in text.splitlines():
        parts = line.split('!')
        name = parts[0]
        if len(parts) < 14 or not parts[-1] or not re.fullmatch(r'[^/\s]+/\S+', name):
            return None
        if name.startswith('Quectel/') and not re.fullmatch(r'Quectel/quectel[0-9]-\S+', name):
            return None
        if name in names:
            return None
        names.add(name)
    if len(names) != active:
        return None
    return sum(name.startswith('Quectel/' + device + '-') for name in names)


def probe(device='quectel0'):
    errors = []
    try:
        f = fields(CLI('quectel show device state ' + device))
        if f.get('Device') != device:
            raise ValueError('unexpected modem')
    except Exception:
        f = {}
        errors.append('无法读取模块通道')
    try:
        raw = CLI('core show channels count')
        counts = re.findall(r'(?m)^(\d+) active channels?$', raw)
        active = int(counts[0]) if len(counts) == 1 else None
    except Exception:
        active = None
        errors.append('无法读取通话状态')
    # What keeps this modem from being restarted: with one modem every channel, as it always was;
    # with several, only the channels of this modem (a call on another SIM is not interrupted by it).
    own = active
    if active and len(modems.ids()) > 1:
        try:
            own = own_channels(CLI('core show channels concise'), active, device)
        except Exception:
            own = None
        if own is None:
            errors.append('无法确认通话所属的模组')
    try:
        contacts = CLI('pjsip show contacts')
        registered = len(re.findall(r'(?m)^\s*Contact:\s+\d+/sip:', contacts))
    except Exception:
        registered = None
    try:
        sms_health = SMS.health()
    except Exception:
        sms_health = {}
        errors.append('无法读取短信服务')
    safe = (own == 0 and f.get('State') in ('Free', 'Not connected', 'GSM not registered')
            and all(f.get(k) in ('Yes', 'No') for k in ('Voice', 'SMS'))
            and all(number(f.get(k)) == 0 for k in ('Calls/Channels', 'Tasks in queue', 'Commands in queue')))
    ready = f.get('State') == 'Free' and f.get('Voice') == 'Yes' and f.get('SMS') == 'Yes'
    return {'state': f.get('State', 'Unknown'), 'registration': f.get('GSM Registration Status', 'Unknown'),
            'signal': f.get('RSSI', 'Unknown'), 'provider': f.get('Provider Name', 'Unknown'),
            'model': f.get('Model', ''), 'voice': f.get('Voice') == 'Yes', 'sms': f.get('SMS') == 'Yes',
            'sim_identified': bool(f.get('IMSI', '').isdigit()), 'active_channels': active, 'own_channels': own,
            'modem_calls': number(f.get('Calls/Channels')), 'tasks': number(f.get('Tasks in queue')),
            'commands': number(f.get('Commands in queue')), 'registered_clients': registered,
            'sms_connected': bool(sms_health.get('connected')), 'safe_to_repair': safe, 'ready': ready,
            'usb_audio': os.path.exists(modems.node(device, 'audio')), 'usb_control': os.path.exists(modems.node(device, 'data')),
            'device': device, 'errors': errors}


def job_status():
    job = read_json(DATA / 'panel-repair.json', {'state': 'idle', 'message': '尚未执行手动修复'})
    if job.get('state') == 'running' and time.time() - job.get('updated_at', 0) > 240:
        message = '上次修复已中断，请刷新状态后重试'
        journal('interrupted', message, result='interrupted', source='manual', device=job.get('device') or 'quectel0')
        job = {**job, 'state': 'interrupted', 'message': message}
        write_json(DATA / 'panel-repair.json', job)
        return job
    return job


def status(force=False, device=None):
    device = device or modems.default_id()
    with _cache_lock:
        cached = _cache.get(device)
        if force or cached is None or time.time() - cached[1] > 5:
            cached = _cache[device] = (probe(device), time.time())
        result, checked = dict(cached[0]), cached[1]
    host = read_json(DATA / 'watchdog-host-health.json', {})
    # the watchdog reports every modem; the summary fields at the top level describe the first one
    mine = (host.get('modems') or {}).get(device)
    if mine:
        host = {**host, 'watchdog_checked_at': mine.get('checked_at', 0), 'watchdog_state': mine.get('state', 'unknown')}
    elif device != 'quectel0':
        host = {**host, 'watchdog_checked_at': 0, 'watchdog_state': 'unknown'}
    result['host'] = {**host, 'fresh': 0 <= time.time() - host.get('checked_at', 0) < 150}
    events = read_json(DATA / 'watchdog-notifications.json', [])
    result['bark'] = {state: sum(t.get('state') == state for e in events for t in e.get('targets', {}).values()) for state in ('sent', 'pending', 'failed')}
    result['bark']['last_sent_at'] = max((e.get('created', 0) for e in events if any(t.get('state') == 'sent' for t in e.get('targets', {}).values())), default=0)
    try:
        result['bark']['enabled'] = sum(t['enabled'] for t in SMS.bark_settings()['targets'])
    except Exception:
        result['bark']['enabled'] = None
    history = []
    try:
        for line in recoveries_path(device).read_text().splitlines()[-5:]:
            stamp, action = line.split()
            history.append({'at': int(stamp), 'action': action})
    except (OSError, ValueError):
        pass
    result.update({'repair': job_status(), 'recoveries': history, 'checked_at': checked})
    return result


class RepairConflict(ValueError):
    pass


def notify(ident, title, body):
    try:
        subprocess.run([sys.executable, str(DATA / 'watchdog-notify.py'), 'enqueue', ident, title, body],
                       timeout=15, capture_output=True, check=False)
    except Exception:
        pass


def journal(*args, **kwargs):
    try:
        return eventlog.action(*args, **kwargs)
    except Exception:
        return None


def update_job(ident, state, message, device=None):
    if state in ('failed', 'deferred'):
        journal('failed' if state == 'failed' else 'deferred', message, result=state, source='manual', device=device or modems.default_id())
    with _job_lock:
        write_json(DATA / 'panel-repair.json', {'id': ident, 'state': state, 'message': message, 'updated_at': time.time(),
                                                'device': device or modems.default_id()})


def _named(device, text):
    """Put the name of the modem in front of a message when the gateway has several."""
    return modems.label(device) + '：' + text if modems.multiple() else text


def repair_lock(*, shared=False):
    """Maintenance needs exclusive access. SMS submissions can share the lock with one another."""
    lock = (DATA / 'ec20-repair.lock').open('a')
    try:
        fcntl.flock(lock, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise RepairConflict('自动巡检、短信或维护任务正在执行，请稍后重试') from None
    return lock


def start_repair(reboot_only=False, device=None):
    lock = repair_lock()
    try:
        device = modems.resolve(device)
        p = status(force=True, device=device)
        if not p['safe_to_repair']:
            raise RepairConflict('存在通话、短信任务，或状态不明；为避免中断业务，暂不修复')
        if reboot_only and not modem.available(device):
            raise RepairConflict('没有可用的备用 AT 口，无法重启模组')
        ident = uuid.uuid4().hex
        if p['ready'] and not reboot_only:
            update_job(ident, 'success', '检查完成：电话和短信通道已就绪，无需重启。实际通话和短信送达仍需测试。', device)
            lock.close()
            return job_status()
        history = recoveries_path(device)
        now = time.time()
        stamps = []
        if history.exists():
            for line in history.read_text().splitlines():
                try:
                    stamps.append(int(line.split()[0]))
                except (ValueError, IndexError):
                    continue
        if any(0 <= now-t < 600 for t in stamps) or sum(0 <= now-t < 3600 for t in stamps) >= 3:
            raise RepairConflict('恢复操作处于冷却期（至少间隔 10 分钟，每小时最多 3 次），请稍后重试')
        with history.open('a') as out:
            out.write(f'{int(now)} manual\n')
        incident = journal('manual', '用户从面板请求重启 EC20 模块' if reboot_only else '用户从面板发起安全修复', source='manual', p=p, device=device)
        update_job(ident, 'running', '正在通知 Bark，并检查电话短信通道…', device)
        threading.Thread(target=repair_worker, args=(ident, lock, incident, reboot_only, device), daemon=True).start()
        return job_status()
    except Exception:
        lock.close()
        raise


def repair_worker(ident, lock, incident, reboot_only=False, device='quectel0'):
    def update_job(ident, state, message):
        globals()['update_job'](ident, state, message, device)

    def status(force=False):
        return globals()['status'](force=force, device=device)

    try:
        notify(ident+'-start', 'EC20 模块重启开始' if reboot_only else 'EC20 手动修复开始', _named(device, '已从管理面板启动模块软重启，蜂窝上网保持关闭。' if reboot_only else '已从管理面板启动安全修复，蜂窝上网保持关闭。'))
        # A call or SMS may arrive while the notification is being delivered.
        if not status(force=True)['safe_to_repair']:
            update_job(ident, 'deferred', '检测到新的通话或短信任务，已停止修复，请稍后重试')
            return
        stages = [] if reboot_only else [('channel', 45, '正在重新连接电话短信通道…')]
        stages.append(('modem', 120, '正在软重启 EC20 模块并等待重新驻网…'))
        for action, seconds, message in stages:
            if not status(force=True)['safe_to_repair']:
                update_job(ident, 'deferred', '通道正在处理任务或状态不明，已停止后续恢复操作')
                return
            if action == 'modem' and not modem.available(device):
                update_job(ident, 'deferred', '没有可用的备用 AT 口，已暂缓重启模组')
                return
            update_job(ident, 'running', message)
            journal(action, message, source='manual', ident=incident, device=device)
            if action == 'channel':
                CLI('quectel restart gracefully ' + device)
            else:
                modem.reboot(device)
            started = time.monotonic()
            until = started + seconds
            while time.monotonic() < until:
                time.sleep(5)
                p = status(force=True)
                if p['ready'] and (action != 'modem' or time.monotonic() - started >= 15):
                    journal('recovered', '检测确认电话短信通道恢复就绪；实际业务仍需测试', result='verified', source='manual', ident=incident, device=device)
                    update_job(ident, 'success', '电话和短信通道已恢复就绪。请拨打 10086 并发送测试短信，确认实际业务。')
                    notify(ident+'-success', 'EC20 修复完成', _named(device, '电话和短信通道已恢复就绪，蜂窝上网保持关闭。'))
                    return
                update_job(ident, 'running', message)
        update_job(ident, 'failed', '修复后仍未恢复驻网，请检查 SIM、天线或供电；自动监控仍会继续检查')
        notify(ident+'-failed', 'EC20 修复未完成', _named(device, '安全修复后仍未恢复，请检查 SIM、天线或供电。'))
    except Exception:
        update_job(ident, 'failed', '修复流程中断，请刷新状态；自动监控仍会继续检查')
    finally:
        lock.close()
