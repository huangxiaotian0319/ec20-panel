import { modemStateLabel } from './labels'
import type { DiagnosticsLike } from './features'

export interface Pill { text: string; tone: 'ok' | 'info' | 'warn' | 'bad' }

export function derivePill(data: DiagnosticsLike | null, error: string): Pill {
  if (error) return { text: '连接异常', tone: 'bad' }
  if (!data) return { text: '检查中', tone: 'warn' }
  if ((data.errors && data.errors.length > 0) || data.state === 'Unknown') return { text: '状态未知', tone: 'bad' }
  // own_channels: the channels of this modem when the gateway has several (a call on another SIM is not this one's)
  if ((data.modem_calls ?? 0) > 0 || (data.own_channels ?? data.active_channels ?? 0) > 0) return { text: '通话中', tone: 'info' }
  if (!String(data.registration || '').startsWith('Registered')) return { text: '未驻网', tone: 'bad' }
  if (data.ready) return { text: '通道就绪', tone: 'ok' }
  return { text: modemStateLabel(data.state), tone: 'warn' }
}
