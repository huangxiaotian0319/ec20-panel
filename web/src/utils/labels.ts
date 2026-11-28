export function modemStateLabel(s?: string | null): string {
  const m: Record<string, string> = {
    'Free': '空闲就绪', 'Not connected': '未连接', 'GSM not registered': '未驻网',
    'Dialing': '拨号中', 'Ring': '来电振铃', 'Active': '通话中', 'Incoming': '来电',
    'SMS': '短信处理中', 'Unknown': '未知'
  }
  return (s && m[s]) || s || '未知'
}
export function registrationLabel(r?: string | null): string {
  const m: Record<string, string> = {
    'Registered, home network': '已注册（本地网络）', 'Registered, roaming': '已注册（漫游）',
    'Not registered, but searching': '未注册，正在搜索', 'Not registered': '未注册',
    'Registration denied': '注册被拒绝', 'Unknown': '未知'
  }
  return (r && m[r]) || r || '—'
}
export function providerLabel(p?: string | null): string {
  const m: Record<string, string> = {
    'CHINA MOBILE': '中国移动', 'CHN-UNICOM': '中国联通', 'CHINA UNICOM': '中国联通',
    'CHN-CT': '中国电信', 'CHINA TELECOM': '中国电信'
  }
  if (!p || p === 'Unknown') return '未知'
  return m[p] || p
}
export function signalLevelLabel(level: number): string {
  return ['无信号', '弱', '一般', '良好', '极好'][Math.max(0, Math.min(4, level))] || '未知'
}
export function signalFromText(text?: string | null): { rssi: number | null; dbm: number | null; level: number } {
  const m = /(-?\d+)\s*,\s*(-?\d+)\s*dBm/i.exec(text || '')
  if (!m) return { rssi: null, dbm: null, level: 0 }
  const rssi = parseInt(m[1], 10)
  const dbm = parseInt(m[2], 10)
  if (!Number.isFinite(rssi) || rssi < 0 || rssi > 31) return { rssi: null, dbm: null, level: 0 }
  const level = rssi >= 20 ? 4 : rssi >= 14 ? 3 : rssi >= 8 ? 2 : rssi >= 2 ? 1 : 0
  return { rssi, dbm: Number.isFinite(dbm) ? dbm : null, level }
}
export function smsStatusLabel(s?: string | null): string {
  const m: Record<string, string> = {
    received: '已接收', sending: '正在提交', queued: '队列中', submitted: '运营商已接受',
    delivered: '已送达', failed: '发送失败', delivery_failed: '送达失败', unknown: '结果待核对'
  }
  return (s && m[s]) || s || '—'
}
export function barkStatusLabel(s?: string | null): string {
  const m: Record<string, string> = {
    pending: '待推送', sent: '已推送', partial: '部分成功', failed: '推送失败', disabled: '未启用'
  }
  return (s && m[s]) || s || '—'
}
export function incidentStatusLabel(s?: string | null): string {
  const m: Record<string, string> = {
    observing: '待确认', confirmed: '异常已确认', repairing: '等待修复结果', waiting: '暂缓修复',
    failed: '需要检查', recovered: '已恢复', transient: '短暂异常已恢复', historical_unknown: '历史结果未知'
  }
  return (s && m[s]) || s || '—'
}
export function recoveryActionLabel(a?: string | null): string {
  const m: Record<string, string> = {
    channel: '通道重连', modem: '模块重启', container: '服务重启', manual: '面板修复'
  }
  return (a && m[a]) || a || '—'
}
export function callStateLabel(s?: string | null): string {
  const m: Record<string, string> = {
    'Up': '通话中', 'Ringing': '振铃', 'RingingIn': '来电振铃', 'RingingOut': '拨号振铃',
    'Dialing': '拨号中', 'Held': '保持', 'On Hold': '保持', 'Down': '已结束', 'Busy': '忙'
  }
  return (s && m[s]) || s || '—'
}
export function callStatusLabel(direction?: string | null, status?: string | null): string {
  if (direction === 'in') return ({ answered: '已接听', missed: '未接', blocked: '已拦截' } as Record<string, string>)[status || ''] || '来电'
  return ({ answered: '已接通', no_answer: '无人接听', busy: '对方忙', failed: '未拨出' } as Record<string, string>)[status || ''] || '去电'
}
export function callTone(direction?: string | null, status?: string | null): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'answered') return 'success'
  if (status === 'missed') return 'danger'
  if (status === 'blocked') return 'info'
  return 'warning'
}
export function esimOperationLabel(op?: string | null): string {
  const m: Record<string, string> = { install: '安装', enable: '启用', disable: '停用', delete: '删除' }
  return (op && m[op]) || op || '—'
}
export function cellStateLabel(s?: string | null): string {
  const m: Record<string, string> = { NOCONN: '已驻留（空闲）', CONNECT: '已连接', SEARCH: '搜网中', LIMSRV: '受限服务' }
  return (s && m[s]) || s || '—'
}
// LTE reference levels commonly used for RSRP (dBm) and SINR (dB).
export function rsrpLevel(v?: number | null): { text: string; tone: 'ok' | 'warn' | 'bad' | 'off' } {
  if (v == null) return { text: '—', tone: 'off' }
  if (v >= -90) return { text: '极好', tone: 'ok' }
  if (v >= -105) return { text: '良好', tone: 'ok' }
  if (v >= -115) return { text: '一般', tone: 'warn' }
  return { text: '弱', tone: 'bad' }
}
export function sinrLevel(v?: number | null): { text: string; tone: 'ok' | 'warn' | 'bad' | 'off' } {
  if (v == null) return { text: '—', tone: 'off' }
  if (v >= 13) return { text: '极好', tone: 'ok' }
  if (v >= 3) return { text: '良好', tone: 'ok' }
  if (v >= -3) return { text: '一般', tone: 'warn' }
  return { text: '干扰大', tone: 'bad' }
}
