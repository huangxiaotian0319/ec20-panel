export interface ModemLike {
  id: string
  label: string
  enabled: boolean
  default: boolean
}

/** The modem to show: the remembered choice while that modem is in service, else the default, else the first. */
export function pickCurrent(list: ModemLike[], selected: string): string {
  const active = list.filter(m => m.enabled)
  if (active.some(m => m.id === selected)) return selected
  return (active.find(m => m.default) || active[0] || list[0])?.id || 'quectel0'
}

/**
 * Whether a stored item (SMS thread, call, incident) should say which modem it belongs to:
 * always when several modems are configured, otherwise only when it is not the one modem there is
 * (records of a modem that was removed).
 */
export function showsModem(list: ModemLike[], device: string | null | undefined): boolean {
  if (!device) return false
  return list.length > 1 || (list.length === 1 && list[0].id !== device)
}

/** Key of an SMS conversation: the same number on two modems is two conversations. */
export function threadKey(t: { device?: string | null; number: string }): string {
  return (t.device || 'quectel0') + '|' + t.number
}

/** localStorage key for "read up to": the first modem keeps the key it had before several modems existed. */
export function seenKeyFor(device: string | null | undefined, number: string): string {
  return !device || device === 'quectel0' ? `sms_seen_${number}` : `sms_seen_${device}_${number}`
}

export interface PortChoice { data: number | null; audio: number | null; side: number | null }

/** Why a choice of serial interfaces cannot be saved, or '' when it can. */
export function portsProblem(p: PortChoice, interfaces: number[]): string {
  if (p.data == null || p.audio == null) return '请选择 AT 口和音频口'
  const chosen = [p.data, p.audio, p.side].filter((v): v is number => v != null)
  if (chosen.some(v => !interfaces.includes(v))) return '所选串口不属于这块模组'
  if (new Set(chosen).size !== chosen.length) return 'AT 口、音频口和备用 AT 口不能是同一个串口'
  return ''
}

/** "全部分机" or the list, for the ring setting of a modem. */
export function ringText(ring: string[] | null | undefined): string {
  if (ring == null) return '全部分机'
  return ring.length ? ring.join('、') : '不响铃（直接挂断）'
}
