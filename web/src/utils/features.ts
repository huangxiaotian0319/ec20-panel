import { fmtTime } from './format'
import { providerLabel, registrationLabel, signalFromText, signalLevelLabel } from './labels'

export type FeatureTone = 'ok' | 'warn' | 'bad'

export interface Feature {
  key: string
  title: string
  value: string
  detail: string
  tone: FeatureTone
}

export interface DiagnosticsLike {
  state?: string | null
  registration?: string | null
  signal?: string | null
  provider?: string | null
  model?: string | null
  voice?: boolean
  sms?: boolean
  sim_identified?: boolean
  active_channels?: number | null
  modem_calls?: number | null
  tasks?: number | null
  commands?: number | null
  registered_clients?: number | null
  sms_connected?: boolean
  usb_audio?: boolean
  usb_control?: boolean
  ready?: boolean
  safe_to_repair?: boolean
  device?: string
  own_channels?: number | null
  errors?: string[]
  host?: {
    checked_at?: number
    wwan_present?: number
    wwan_up?: number
    firewall_blocked?: number
    cron_enabled?: number
    enabled?: number
    watchdog_checked_at?: number
    watchdog_state?: string
    fresh?: boolean
  } | null
  bark?: {
    sent?: number
    pending?: number
    failed?: number
    last_sent_at?: number | null
    enabled?: number | null
  } | null
  repair?: { id?: string; state?: string; message?: string; updated_at?: number; device?: string } | null
  recoveries?: { at: number; action: string }[]
  checked_at?: number
}

export interface FeatureOptions {
  now: number
  protocol: string
  host: string
}

export function deriveFeatures(d: DiagnosticsLike, opts: FeatureOptions): Feature[] {
  const host = d.host || {}
  const bark = d.bark || {}
  const registered = String(d.registration || '').startsWith('Registered')
  const running = d.repair?.state === 'running'
  const monitor = !!(host.fresh && host.enabled && host.cron_enabled &&
    ((opts.now - (host.watchdog_checked_at || 0)) < 150 || running))
  const blocked = !!(host.fresh && !host.wwan_up && host.firewall_blocked)
  const barkEnabled = bark.enabled || 0
  const lastBark = bark.last_sent_at ? fmtTime(bark.last_sent_at) : '尚无记录'
  const lastWatch = host.watchdog_checked_at ? fmtTime(host.watchdog_checked_at) : '无记录'

  return [
    {
      key: 'module',
      title: '模块与 SIM',
      value: d.usb_control && d.sim_identified ? '已识别' : d.usb_control ? 'SIM 待确认' : '设备未连接',
      detail: d.model || '检查模块供电与 USB',
      tone: d.usb_control && d.sim_identified ? 'ok' : 'bad'
    },
    {
      key: 'network',
      title: '网络驻网',
      value: registered ? `已注册 · ${providerLabel(d.provider)}` : '未注册 / 待确认',
      detail: registrationLabel(d.registration),
      tone: registered ? 'ok' : 'bad'
    },
    {
      key: 'signal',
      title: '信号强度',
      value: (() => { const g = signalFromText(d.signal); return g.rssi != null ? `${g.dbm ?? '—'} dBm（${signalLevelLabel(g.level)}）` : '未知' })(),
      detail: (() => { const g = signalFromText(d.signal); return g.rssi != null ? `RSSI ${g.rssi} · 来自 EC20 的信号读数` : '来自 EC20 的信号读数' })(),
      tone: registered ? 'ok' : 'warn'
    },
    {
      key: 'voice',
      title: '电话通道',
      value: d.voice && registered ? (d.modem_calls ? '通话处理中' : '通道就绪') : '暂不可用',
      detail: `当前通话通道：${d.active_channels ?? '未知'} · 分机已注册：${d.registered_clients ?? '未知'}`,
      tone: d.voice && registered ? 'ok' : 'warn'
    },
    {
      key: 'sms',
      title: '短信收发',
      value: d.sms && registered && d.sms_connected ? '通道就绪' : '连接中 / 待检查',
      detail: `短信事件连接：${d.sms_connected ? '正常' : '未连接'} · 排队任务：${d.tasks ?? '未知'}`,
      tone: d.sms && registered && d.sms_connected ? 'ok' : 'warn'
    },
    {
      key: 'bark',
      title: 'Bark 推送',
      value: barkEnabled ? `${barkEnabled} 个地址已启用` : '未启用 / 待确认',
      detail: `状态通知：成功 ${bark.sent ?? 0} · 待重试 ${bark.pending ?? 0} · 失败 ${bark.failed ?? 0}；最近接受：${lastBark}`,
      tone: barkEnabled && !(bark.failed ?? 0) ? 'ok' : 'warn'
    },
    {
      key: 'monitor',
      title: '自动监控与恢复',
      value: monitor ? '已运行 · 每分钟检查' : host.fresh && !host.enabled ? '已暂停' : '未确认 / 状态过期',
      detail: `连续 3 次异常告警；恢复间隔 10 分钟，每小时最多 3 次。最近巡检：${lastWatch}`,
      tone: monitor ? 'ok' : 'warn'
    },
    {
      key: 'cellular',
      title: '蜂窝上网',
      value: blocked ? '已关闭并阻断' : host.fresh ? '需要检查' : '等待宿主机检查',
      detail: host.fresh
        ? `接口：${host.wwan_up ? '开启' : '关闭'} · 防火墙：${host.firewall_blocked ? '已阻断' : '未确认'}`
        : '宿主机状态超过 150 秒未更新',
      tone: blocked ? 'ok' : 'bad'
    },
    {
      key: 'connection',
      title: '管理页面连接',
      value: opts.protocol === 'https:' ? 'HTTPS 已连接' : 'HTTP 连接',
      detail: opts.host,
      tone: opts.protocol === 'https:' ? 'ok' : 'warn'
    }
  ]
}
