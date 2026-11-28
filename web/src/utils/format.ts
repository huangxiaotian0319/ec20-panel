export function maskMiddle(value: string | null | undefined): string {
  if (value == null) return '—'
  const s = String(value)
  if (!s) return '—'
  if (s.length <= 8) return '••••'
  return s.slice(0, 4) + '•'.repeat(s.length - 8) + s.slice(-4)
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return '未知'
  let rest = Math.floor(seconds)
  if (rest < 0) rest = 0
  const days = Math.floor(rest / 86400)
  rest -= days * 86400
  const hours = Math.floor(rest / 3600)
  rest -= hours * 3600
  const minutes = Math.floor(rest / 60)
  const secs = rest - minutes * 60
  const parts: string[] = []
  if (days) parts.push(`${days} 天`)
  if (hours) parts.push(`${hours} 小时`)
  if (minutes) parts.push(`${minutes} 分`)
  if (secs || parts.length === 0) parts.push(`${secs} 秒`)
  return parts.slice(0, 2).join(' ')
}

export function fmtTime(ts: number | null | undefined): string {
  if (ts == null || !Number.isFinite(ts)) return '—'
  const d = new Date(ts * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export function fmtDateTime(ts: number | null | undefined): string {
  if (ts == null || !Number.isFinite(ts)) return '—'
  const d = new Date(ts * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

export function fmtDate(ts: number | null | undefined): string {
  if (ts == null || !Number.isFinite(ts)) return '—'
  const d = new Date(ts * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

export function fmtRelative(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (ts == null || !Number.isFinite(ts)) return '—'
  const diff = Math.max(0, now - ts)
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)} 天前`
  return fmtDate(ts)
}

// chan_quectel can report the SMS center as UCS-2 hex (cut to its field size) when the modem
// charset is UCS2, e.g. "002B003800360031003" for "+861…". Returns null for ordinary values.
export function decodeUcs2Hex(value: string | null | undefined): { text: string; truncated: boolean } | null {
  if (!value || !/^[0-9A-Fa-f]{8,}$/.test(value)) return null
  let text = ''
  for (let i = 0; i + 4 <= value.length; i += 4) {
    const code = parseInt(value.slice(i, i + 4), 16)
    if (code < 0x20 || code > 0x7e) return null
    text += String.fromCharCode(code)
  }
  return { text, truncated: value.length % 4 !== 0 }
}
