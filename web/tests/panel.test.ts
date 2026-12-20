import { describe, expect, it } from 'vitest'
import { maskMiddle, formatDuration, decodeUcs2Hex } from '../src/utils/format'
import { estimateSms } from '../src/utils/sms'
import { validateSmsNumber, validateSmsBody, validateExtension } from '../src/utils/validate'
import { nextSendDraft } from '../src/utils/sendDraft'
import { deriveFeatures, type DiagnosticsLike } from '../src/utils/features'
import { derivePill } from '../src/utils/pill'
import { draftIdFor } from '../src/utils/sendDraft'
import { signalFromText } from '../src/utils/labels'
import { isThreadUnread, deleteThrough } from '../src/utils/threads'
import { pickCurrent, showsModem, threadKey, seenKeyFor, portsProblem, ringText } from '../src/utils/modems'

const healthy: DiagnosticsLike = {
  state: 'Free',
  registration: 'Registered, home network',
  signal: '25, -63 dBm',
  provider: 'CHINA MOBILE',
  model: 'EC20F',
  voice: true,
  sms: true,
  sim_identified: true,
  active_channels: 0,
  modem_calls: 0,
  tasks: 0,
  commands: 0,
  registered_clients: 2,
  sms_connected: true,
  usb_audio: true,
  usb_control: true,
  ready: true,
  errors: [],
  host: {
    checked_at: 1795422181,
    wwan_present: 1,
    wwan_up: 0,
    firewall_blocked: 1,
    cron_enabled: 1,
    enabled: 1,
    watchdog_checked_at: 1795422180,
    watchdog_state: 'healthy',
    fresh: true
  },
  bark: { sent: 4, pending: 0, failed: 0, last_sent_at: 1794844801.67, enabled: 2 },
  repair: { id: 'x', state: 'success', message: 'ok', updated_at: 1794217924.73 },
  recoveries: [],
  checked_at: 1795422232.2
}

const OPTS = { now: 1795422180 + 30, protocol: 'https:', host: 'panel.example.com:18080' }

describe('nextSendDraft', () => {
  const id = 'a'.repeat(32)
  it('clears text and rotates id on accepted outcomes', () => {
    for (const status of ['submitted', 'queued', 'delivered']) {
      const out = nextSendDraft({ id, text: 'hi' }, { status })
      expect(out.text).toBe('')
      expect(out.id).toMatch(/^[0-9a-f]{32}$/)
      expect(out.id).not.toBe(id)
    }
  })
  it.each(['failed', 'delivery_failed'])('keeps text but rotates id on %s', status => {
    const out = nextSendDraft({ id, text: 'hi' }, { status })
    expect(out.text).toBe('hi')
    expect(out.id).not.toBe(id)
  })
  it('keeps id and text on unknown/sending/error', () => {
    for (const outcome of [{ status: 'unknown' }, { status: 'sending' }, { error: true }]) {
      const out = nextSendDraft({ id, text: 'hi' }, outcome)
      expect(out).toEqual({ id, text: 'hi' })
    }
  })
})

describe('deriveFeatures', () => {
  it('healthy sample: nine ok tiles', () => {
    const f = deriveFeatures(healthy, OPTS)
    expect(f.map((x) => x.key)).toEqual(['module', 'network', 'signal', 'voice', 'sms', 'bark', 'monitor', 'cellular', 'connection'])
    expect(f.every((x) => x.tone === 'ok')).toBe(true)
    expect(f.map((x) => x.value)).toEqual([
      '已识别', '已注册 · 中国移动', '-63 dBm（极好）', '通道就绪', '通道就绪',
      '2 个地址已启用', '已运行 · 每分钟检查', '已关闭并阻断', 'HTTPS 已连接'
    ])
    expect(f[1].detail).toBe('已注册（本地网络）')
    expect(f[2].detail).toBe('RSSI 25 · 来自 EC20 的信号读数')
  })

  it('stale host facts', () => {
    const d = { ...healthy, host: { ...healthy.host!, fresh: false } }
    const f = deriveFeatures(d, OPTS)
    expect(f[6].value).toBe('未确认 / 状态过期')
    expect(f[6].tone).toBe('warn')
    expect(f[7].value).toBe('等待宿主机检查')
    expect(f[7].tone).toBe('bad')
  })

  it('unregistered variant', () => {
    const d = { ...healthy, registration: 'Not registered, but searching' }
    const f = deriveFeatures(d, OPTS)
    expect(f[1].value).toBe('未注册 / 待确认')
    expect(f[1].detail).toBe('未注册，正在搜索')
    expect(f[1].tone).toBe('bad')
    expect(f[3].value).toBe('暂不可用')
    expect(f[3].tone).toBe('warn')
    expect(f[4].value).toBe('连接中 / 待检查')
    expect(f[4].tone).toBe('warn')
    expect(f[2].tone).toBe('warn')
  })

  it('usb/sim variants', () => {
    expect(deriveFeatures({ ...healthy, usb_control: false }, OPTS)[0].value).toBe('设备未连接')
    expect(deriveFeatures({ ...healthy, usb_control: false }, OPTS)[0].tone).toBe('bad')
    expect(deriveFeatures({ ...healthy, sim_identified: false }, OPTS)[0].value).toBe('SIM 待确认')
    expect(deriveFeatures({ ...healthy, sim_identified: false }, OPTS)[0].tone).toBe('bad')
  })

  it('host variants', () => {
    const up = deriveFeatures({ ...healthy, host: { ...healthy.host!, wwan_up: 1 } }, OPTS)
    expect(up[7].value).toBe('需要检查')
    expect(up[7].tone).toBe('bad')
    const paused = deriveFeatures({ ...healthy, host: { ...healthy.host!, enabled: 0 } }, OPTS)
    expect(paused[6].value).toBe('已暂停')
    expect(paused[6].tone).toBe('warn')
  })

  it('call in progress', () => {
    const f = deriveFeatures({ ...healthy, modem_calls: 1 }, OPTS)
    expect(f[3].value).toBe('通话处理中')
    expect(f[3].tone).toBe('ok')
  })

  it('bark variants', () => {
    const failed = deriveFeatures({ ...healthy, bark: { ...healthy.bark!, failed: 1 } }, OPTS)
    expect(failed[5].tone).toBe('warn')
    const off = deriveFeatures({ ...healthy, bark: { ...healthy.bark!, enabled: 0 } }, OPTS)
    expect(off[5].value).toBe('未启用 / 待确认')
    expect(off[5].tone).toBe('warn')
  })

  it('http warns', () => {
    const f = deriveFeatures(healthy, { ...OPTS, protocol: 'http:' })
    expect(f[8].value).toBe('HTTP 连接')
    expect(f[8].tone).toBe('warn')
  })

  it('running repair keeps monitor alive past watchdog staleness', () => {
    const d: DiagnosticsLike = {
      ...healthy,
      repair: { state: 'running' },
      host: { ...healthy.host!, watchdog_checked_at: 1795422180 - 200 }
    }
    const f = deriveFeatures(d, { ...OPTS, now: 1795422180 + 30 })
    expect(f[6].value).toBe('已运行 · 每分钟检查')
  })
})

describe('estimateSms', () => {
  const cases: [string, number, number, number][] = [
    ['', 0, 0, 0],
    ['hello', 5, 1, 1],
    ['a'.repeat(71), 71, 1, 2],
    ['a'.repeat(160), 160, 1, 3],
    ['a'.repeat(161), 161, 2, 3],
    ['a'.repeat(306), 306, 2, 5],
    ['a'.repeat(307), 307, 3, 5],
    ['€'.repeat(80), 80, 1, 2],
    ['€'.repeat(81), 81, 2, 2],
    ['你好', 2, 1, 1],
    ['中'.repeat(70), 70, 1, 1],
    ['中'.repeat(71), 71, 2, 2],
    ['中'.repeat(134), 134, 2, 2],
    ['中'.repeat(135), 135, 3, 3]
  ]
  it.each(cases)('estimateSms(%j) -> %o', (text, chars, min, max) => {
    expect(estimateSms(text)).toEqual({ chars, min, max })
  })
})

describe('maskMiddle', () => {
  it('masks middle keeping 4+4', () => {
    expect(maskMiddle('860000000000001')).toBe('8600•••••••0001')
  })
  it('short values become bullets', () => {
    expect(maskMiddle('12345678')).toBe('••••')
    expect(maskMiddle('1234567')).toBe('••••')
  })
  it('null/empty', () => {
    expect(maskMiddle(null)).toBe('—')
    expect(maskMiddle('')).toBe('—')
    expect(maskMiddle(undefined)).toBe('—')
  })
})

describe('formatDuration', () => {
  it('formats', () => {
    expect(formatDuration(null)).toBe('未知')
    expect(formatDuration(59)).toBe('59 秒')
    expect(formatDuration(781.5)).toBe('13 分 1 秒')
    expect(formatDuration(3725)).toBe('1 小时 2 分')
    expect(formatDuration(90000)).toBe('1 天 1 小时')
  })
})

describe('isThreadUnread', () => {
  const thread = (dir: string, created: number) => ({ number: '123', last: { direction: dir, created } })
  it('unread only for newer inbound', () => {
    expect(isThreadUnread(thread('in', 100), 99)).toBe(true)
    expect(isThreadUnread(thread('in', 100), 100)).toBe(false)
    expect(isThreadUnread(thread('in', 100), undefined)).toBe(true)
    expect(isThreadUnread(thread('out', 100), 0)).toBe(false)
  })
})

describe('validators', () => {
  it('sms number', () => {
    expect(validateSmsNumber('+8613800138000')).toBeNull()
    expect(validateSmsNumber('138 0013')).not.toBeNull()
    expect(validateSmsNumber('')).not.toBeNull()
    expect(validateSmsNumber('abc')).not.toBeNull()
  })
  it('sms body', () => {
    expect(validateSmsBody('你好')).toBeNull()
    expect(validateSmsBody('a😀b')).not.toBeNull()
    expect(validateSmsBody('x'.repeat(501))).not.toBeNull()
    expect(validateSmsBody('x'.repeat(500))).toBeNull()
    expect(validateSmsBody('')).not.toBeNull()
    expect(validateSmsBody('a\nb\tc')).toBeNull()
  })
  it('extension', () => {
    expect(validateExtension({ number: '123', name: 'x' })).not.toBeNull()
    expect(validateExtension({ number: '1001', name: 'bad/name' })).not.toBeNull()
    expect(validateExtension({ number: '1001', name: 'ok', password: 'short' })).not.toBeNull()
    expect(validateExtension({ number: '1001', name: 'ok', password: '' })).toBeNull()
    expect(validateExtension({ number: '1001', name: '客厅话机' })).toBeNull()
  })
})


describe('derivePill', () => {
  const pill = (d: any, e = '') => derivePill(d, e)
  it('request failure wins even with data', () => {
    expect(pill(null, 'x')).toEqual({ text: '连接异常', tone: 'bad' })
    expect(pill(healthy, 'x')).toEqual({ text: '连接异常', tone: 'bad' })
  })
  it('healthy ready', () => {
    expect(pill(healthy, '')).toEqual({ text: '通道就绪', tone: 'ok' })
  })
  it('errors or Unknown state', () => {
    expect(pill({ state: 'Unknown', registration: 'Unknown', errors: ['无法读取模块通道'], ready: false }, '')).toEqual({ text: '状态未知', tone: 'bad' })
  })
  it('call in progress', () => {
    expect(pill({ ...healthy, modem_calls: 1 }, '')).toEqual({ text: '通话中', tone: 'info' })
  })
  it('unregistered', () => {
    expect(pill({ ...healthy, registration: 'Not registered, but searching', state: 'GSM not registered' }, '')).toEqual({ text: '未驻网', tone: 'bad' })
  })
  it('translated state warn', () => {
    expect(pill({ state: 'SMS', registration: 'Registered, home network', ready: false, modem_calls: 0, active_channels: 0, errors: [] }, '')).toEqual({ text: '短信处理中', tone: 'warn' })
  })
})

describe('draftIdFor', () => {
  const hex = /^[0-9a-f]{32}$/
  it('same number+body keeps id', () => {
    const p = { id: 'a'.repeat(32), number: '138', body: 'hi' }
    expect(draftIdFor(p, '138', 'hi')).toBe(p.id)
  })
  it('changed body or number rotates', () => {
    const p = { id: 'a'.repeat(32), number: '138', body: 'hi' }
    const b = draftIdFor(p, '138', 'bye')
    const c = draftIdFor(p, '139', 'hi')
    expect(b).toMatch(hex); expect(b).not.toBe(p.id)
    expect(c).toMatch(hex); expect(c).not.toBe(p.id)
  })
  it('null prev gives fresh id', () => {
    expect(draftIdFor(null, '138', 'hi')).toMatch(hex)
  })
})

describe('signalFromText', () => {
  it('parses rssi/dbm/level', () => {
    expect(signalFromText('25, -63 dBm')).toEqual({ rssi: 25, dbm: -63, level: 4 })
    expect(signalFromText('9, -95 dBm').level).toBe(2)
    expect(signalFromText('99, unknown or unmeasurable')).toEqual({ rssi: null, dbm: null, level: 0 })
    expect(signalFromText('Unknown')).toEqual({ rssi: null, dbm: null, level: 0 })
  })
})

describe('decodeUcs2Hex', () => {
  it('decodes complete UCS-2 hex and flags truncation', () => {
    expect(decodeUcs2Hex('002B0038003600310033')).toEqual({ text: '+8613', truncated: false })
    expect(decodeUcs2Hex('002B003800360031003')).toEqual({ text: '+861', truncated: true })
  })
  it('leaves ordinary values alone', () => {
    expect(decodeUcs2Hex('+8613800250500')).toBeNull()
    expect(decodeUcs2Hex('8613800250500')).toBeNull()
    expect(decodeUcs2Hex('008613800250500')).toBeNull()
    expect(decodeUcs2Hex('')).toBeNull()
    expect(decodeUcs2Hex(null)).toBeNull()
  })
})


describe('deleteThrough', () => {
  it('thread newer wins', () => {
    expect(deleteThrough({ last: { created: 100 } }, [{ created: 50 }, { created: 80 }])).toBe(100)
  })
  it('message newer wins', () => {
    expect(deleteThrough({ last: { created: 50 } }, [{ created: 90 }])).toBe(90)
  })
  it('empty -> 0', () => {
    expect(deleteThrough(null, [])).toBe(0)
    expect(deleteThrough(undefined, [])).toBe(0)
    expect(deleteThrough({ last: null }, [])).toBe(0)
  })
})

import { chartShape } from '../src/utils/chart'
import { callStatusLabel, callTone, rsrpLevel, sinrLevel, cellStateLabel, esimOperationLabel } from '../src/utils/labels'

describe('chartShape', () => {
  const pts = (values: (number | null)[], registered: boolean[] = []) =>
    values.map((v, i) => ({ t: 1000 + i * 60, rsrp: v, registered: registered[i] ?? true }))
  it('one unbroken line with stats', () => {
    const s = chartShape(pts([-100, -95, -90]), 'rsrp', 1000, 1120, 120, 100)
    expect(s.lines).toHaveLength(1)
    expect(s.lines[0].startsWith('M0 ')).toBe(true)
    expect(s.lines[0]).toContain('L120 ')
    expect([s.min, s.max, s.avg, s.last]).toEqual([-100, -90, -95, -90])
    expect(s.gaps).toEqual([])
    expect(s.y(s.hi)).toBe(0)
    expect(s.y(s.lo)).toBe(100)
    expect(s.y(-90)).toBeLessThan(s.y(-100)) // stronger signal is drawn higher
  })
  it('breaks the line at missing readings and unregistered samples, merging adjacent gaps', () => {
    const s = chartShape(pts([-100, null, -99, -98, -97, -96], [true, true, true, false, false, true]), 'rsrp', 1000, 1360, 360, 100)
    expect(s.lines).toHaveLength(3)
    expect(s.gaps).toHaveLength(2)
    expect(s.gaps[1].width).toBe(120) // two unregistered minutes drawn as one block
    expect(s.avg).toBe(-98) // unregistered samples are not averaged in
  })
  it('breaks the line where buckets are missing from the timeline', () => {
    const s = chartShape([{ t: 1000, rsrp: -90 }, { t: 1060, rsrp: -91 }, { t: 1600, rsrp: -92 }], 'rsrp', 1000, 1600, 600, 100)
    expect(s.lines).toHaveLength(2)
  })
  it('empty and all-null series', () => {
    expect(chartShape([], 'rsrp', 0, 100, 100, 100).min).toBeNull()
    const s = chartShape(pts([null, null]), 'rsrp', 1000, 1060, 100, 100)
    expect([s.min, s.last, s.lines.length, s.gaps.length]).toEqual([null, null, 0, 1])
  })
})

describe('call and cellular labels', () => {
  it('call status', () => {
    expect(callStatusLabel('in', 'missed')).toBe('未接')
    expect(callStatusLabel('in', 'blocked')).toBe('已拦截')
    expect(callStatusLabel('out', 'no_answer')).toBe('无人接听')
    expect(callStatusLabel('out', 'failed')).toBe('未拨出')
    expect(callTone('in', 'missed')).toBe('danger')
    expect(callTone('out', 'answered')).toBe('success')
  })
  it('signal levels', () => {
    expect(rsrpLevel(-85).text).toBe('极好')
    expect(rsrpLevel(-103).tone).toBe('ok')
    expect(rsrpLevel(-110).tone).toBe('warn')
    expect(rsrpLevel(-120).tone).toBe('bad')
    expect(rsrpLevel(null).tone).toBe('off')
    expect(sinrLevel(-9).tone).toBe('bad')
    expect(sinrLevel(5).tone).toBe('ok')
  })
  it('names', () => {
    expect(cellStateLabel('NOCONN')).toBe('已驻留（空闲）')
    expect(cellStateLabel('XYZ')).toBe('XYZ')
    expect(esimOperationLabel('install')).toBe('安装')
  })
})

describe('several modems', () => {
  const one = [{ id: 'quectel0', label: '模组 1', enabled: true, default: true }]
  const two = [...one, { id: 'quectel1', label: '副卡', enabled: true, default: false }]
  it('current modem: the remembered one while in service, else the default', () => {
    expect(pickCurrent(two, 'quectel1')).toBe('quectel1')
    expect(pickCurrent(two, '')).toBe('quectel0')
    expect(pickCurrent(two, 'quectel7')).toBe('quectel0')
    expect(pickCurrent([two[0], { ...two[1], enabled: false }], 'quectel1')).toBe('quectel0')
    expect(pickCurrent([{ ...two[0], enabled: false, default: false }, { ...two[1], default: true }], 'quectel0')).toBe('quectel1')
    expect(pickCurrent([], 'quectel1')).toBe('quectel0')
  })
  it('modem tags: never with one modem, unless the record is from a removed one', () => {
    expect(showsModem(one, 'quectel0')).toBe(false)
    expect(showsModem(one, 'quectel1')).toBe(true)
    expect(showsModem(two, 'quectel0')).toBe(true)
    expect(showsModem(two, null)).toBe(false)
    expect(showsModem([], 'quectel0')).toBe(false)
  })
  it('conversations and read markers are per modem; the first modem keeps its old keys', () => {
    expect(threadKey({ device: 'quectel1', number: '10086' })).not.toBe(threadKey({ device: 'quectel0', number: '10086' }))
    expect(threadKey({ number: '10086' })).toBe(threadKey({ device: 'quectel0', number: '10086' }))
    expect(seenKeyFor('quectel0', '10086')).toBe('sms_seen_10086')
    expect(seenKeyFor(undefined, '10086')).toBe('sms_seen_10086')
    expect(seenKeyFor('quectel1', '10086')).toBe('sms_seen_quectel1_10086')
  })
  it('a retry keeps its id only for the same message through the same modem', () => {
    const prev = { id: 'a'.repeat(32), number: '10086', body: 'x', device: 'quectel1' }
    expect(draftIdFor(prev, '10086', 'x', 'quectel1')).toBe(prev.id)
    expect(draftIdFor(prev, '10086', 'x', 'quectel0')).not.toBe(prev.id)
    expect(draftIdFor(prev, '10086', 'x')).not.toBe(prev.id)
    expect(draftIdFor({ id: 'b'.repeat(32), number: '10086', body: 'x' }, '10086', 'x')).toBe('b'.repeat(32))
  })
  it('serial port choice', () => {
    expect(portsProblem({ data: 2, audio: 1, side: 3 }, [0, 1, 2, 3])).toBe('')
    expect(portsProblem({ data: 2, audio: 1, side: null }, [0, 1, 2, 3])).toBe('')
    expect(portsProblem({ data: null, audio: 1, side: null }, [0, 1, 2, 3])).toContain('请选择')
    expect(portsProblem({ data: 2, audio: 2, side: null }, [0, 1, 2, 3])).toContain('同一个')
    expect(portsProblem({ data: 2, audio: 1, side: 2 }, [0, 1, 2, 3])).toContain('同一个')
    expect(portsProblem({ data: 2, audio: 9, side: null }, [0, 1, 2, 3])).toContain('不属于')
  })
  it('ring setting and status pill', () => {
    expect(ringText(null)).toBe('全部分机')
    expect(ringText(['1001', '1002'])).toBe('1001、1002')
    expect(ringText([])).toContain('不响铃')
    // a call on another SIM (channels exist, none of them this modem's) does not make this modem "in a call"
    expect(derivePill({ ...healthy, active_channels: 2, own_channels: 0 }, '').text).toBe('通道就绪')
    expect(derivePill({ ...healthy, active_channels: 2, own_channels: 1 }, '').text).toBe('通话中')
    expect(derivePill({ ...healthy, active_channels: 2 }, '').text).toBe('通话中')
  })
})

import { operatorName, registrationText, operatorStatusLabel, selectionText, restrictions } from '../src/utils/network'

describe('network selection texts', () => {
  it('operator names', () => {
    expect(operatorName('46000', 'CHINA MOBILE')).toBe('中国移动')
    expect(operatorName('46011', 'CHN-CT')).toBe('中国电信')
    expect(operatorName('26001', 'Plus')).toBe('Plus')
    expect(operatorName('26001', '')).toBe('26001')
    expect(operatorName(null, '46001')).toBe('中国联通')
    expect(operatorName(null, null)).toBe('—')
  })
  it('registration and operator status', () => {
    expect(registrationText('home')).toEqual({ text: '已注册', tone: 'ok' })
    expect(registrationText('roaming').tone).toBe('ok')
    expect(registrationText('searching').tone).toBe('warn')
    expect(registrationText('denied')).toEqual({ text: '被网络拒绝', tone: 'bad' })
    expect(registrationText(null)).toEqual({ text: '读取不到', tone: 'off' })
    expect(operatorStatusLabel('current').text).toBe('当前')
    expect(operatorStatusLabel('forbidden').type).toBe('danger')
    expect(operatorStatusLabel('x').text).toBe('未知')
  })
  it('selection in one line', () => {
    expect(selectionText({ mode: 'auto', operator: 'CHINA MOBILE', act: '4G' })).toBe('自动选择 · CHINA MOBILE 4G')
    expect(selectionText({ mode: 'auto', operator: null })).toBe('自动选择 · 还没有驻网')
    expect(selectionText({ mode: 'manual', operator: '46001', act: '4G' })).toBe('手动 · 中国联通 4G')
    expect(selectionText({ mode: 'manual', operator: '26001' })).toBe('手动 · 26001')
    expect(selectionText({ mode: 'off' })).toBe('已注销（模组不驻网）')
    expect(selectionText({})).toBe('读取不到')
  })
  it('restrictions that stay in the modem', () => {
    expect(restrictions({ mode: 'auto', rat: 'auto', roaming: 'auto' })).toEqual([])
    expect(restrictions({ mode: 'auto', rat: null, roaming: null })).toEqual([])
    expect(restrictions({ mode: 'manual', rat: '4g', roaming: 'off' })).toEqual(['运营商固定为手动选择', '网络制式限制为仅 4G', '禁止漫游'])
    expect(restrictions({ mode: 'off', roaming: 'on' })).toEqual(['模组已从网络注销'])
  })
})
