// Texts for the network selection card (GET /api/network).
export interface NetworkLike {
  mode?: string | null
  operator?: string | null
  act?: string | null
  rat?: string | null
  roaming?: string | null
}

const OPERATORS: Record<string, string> = {
  '46000': '中国移动', '46002': '中国移动', '46004': '中国移动', '46007': '中国移动', '46008': '中国移动', '46013': '中国移动',
  '46001': '中国联通', '46006': '中国联通', '46009': '中国联通',
  '46003': '中国电信', '46005': '中国电信', '46011': '中国电信',
  '46015': '中国广电'
}
/** Name shown for a network: the Chinese name of a mainland operator, else what the modem reported. */
export function operatorName(plmn?: string | null, reported?: string | null): string {
  return (plmn && OPERATORS[plmn]) || (reported && OPERATORS[reported]) || reported || plmn || '—'
}

export const RAT_OPTIONS = [
  { value: 'auto', label: '自动' }, { value: '4g', label: '仅 4G' }, { value: '3g', label: '仅 3G' }, { value: '2g', label: '仅 2G' }
]
export const ROAMING_OPTIONS = [
  { value: 'auto', label: '自动' }, { value: 'on', label: '允许漫游' }, { value: 'off', label: '禁止漫游' }
]

export function registrationText(s?: string | null): { text: string; tone: 'ok' | 'warn' | 'bad' | 'off' } {
  const m: Record<string, { text: string; tone: 'ok' | 'warn' | 'bad' | 'off' }> = {
    home: { text: '已注册', tone: 'ok' }, roaming: { text: '已注册（漫游）', tone: 'ok' },
    searching: { text: '正在搜索网络', tone: 'warn' }, denied: { text: '被网络拒绝', tone: 'bad' },
    idle: { text: '未注册，也没有在搜索', tone: 'bad' }, unknown: { text: '未知', tone: 'warn' }
  }
  return (s && m[s]) || { text: '读取不到', tone: 'off' }
}

export function operatorStatusLabel(s?: string | null): { text: string; type: 'success' | 'info' | 'danger' | 'warning' } {
  if (s === 'current') return { text: '当前', type: 'success' }
  if (s === 'available') return { text: '可用', type: 'info' }
  if (s === 'forbidden') return { text: '禁止', type: 'danger' }
  return { text: '未知', type: 'warning' }
}

/** How the operator is chosen, in one line. */
export function selectionText(n: NetworkLike): string {
  if (n.mode === 'auto') return n.operator ? `自动选择 · ${operatorName(null, n.operator)}${n.act ? ' ' + n.act : ''}` : '自动选择 · 还没有驻网'
  if (n.mode === 'manual') return `手动 · ${operatorName(n.operator, n.operator)}${n.act ? ' ' + n.act : ''}`
  if (n.mode === 'off') return '已注销（模组不驻网）'
  return n.mode ? '其他模式' : '读取不到'
}

/** Settings that keep the modem from choosing freely; they stay in the modem until changed back. */
export function restrictions(n: NetworkLike): string[] {
  const out: string[] = []
  if (n.mode === 'manual') out.push('运营商固定为手动选择')
  if (n.mode === 'off') out.push('模组已从网络注销')
  if (n.rat && n.rat !== 'auto') out.push(`网络制式限制为${RAT_OPTIONS.find(o => o.value === n.rat)?.label || n.rat}`)
  if (n.roaming === 'off') out.push('禁止漫游')
  return out
}
