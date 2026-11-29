import { defineStore } from 'pinia'
import { apiGet, apiPost } from '../services/api'
import { pickCurrent, type ModemLike } from '../utils/modems'

export interface ModemLive {
  state: string
  registration: string
  registered: boolean
  provider: string | null
  signal: { rssi: number | null; dbm: number | null; level: number }
  voice: boolean
  sms: boolean
  model: string | null
  subscriber_number: string | null
  ready: boolean
}

export interface Modem extends ModemLike {
  name: string
  usb: string | null
  data: number | null
  audio: number | null
  side: number | null
  ring: string[] | null
  plugged: boolean
  present: boolean
  ports: { data: boolean; audio: boolean; side: boolean }
  model: string | null
  usb_id: string | null
  interfaces: number[]
  problem: string | null
  live: ModemLive | null
}

export interface DetectedModem {
  usb: string
  usb_id: string
  model: string | null
  known: boolean
  product: string
  interfaces: number[]
  suggestion: { data: number | null; audio: number | null; side: number | null }
}

interface ModemsResponse { modems: Modem[]; detected: DetectedModem[]; limit: number }

const KEY = 'ec20_modem'
function remembered(): string {
  try { return localStorage.getItem(KEY) || '' } catch { return '' }
}

export const useModemsStore = defineStore('modems', {
  state: () => ({
    list: [] as Modem[],
    detected: [] as DetectedModem[],
    limit: 8,
    loaded: false,
    loading: false,
    error: '',
    selected: remembered()
  }),
  getters: {
    enabled: (state): Modem[] => state.list.filter(m => m.enabled),
    /** More than one modem in service: pages show which modem they are about and requests name it. */
    multiple(): boolean { return this.enabled.length > 1 },
    /** The modem the status pages show: the one picked in the header while it is in service, else the default one. */
    currentId(state): string { return pickCurrent(state.list, state.selected) },
    current(): Modem | undefined { return this.list.find(m => m.id === this.currentId) },
    defaultId: (state): string => state.list.find(m => m.default)?.id || 'quectel0',
    labels: (state): Record<string, string> => Object.fromEntries(state.list.map(m => [m.id, m.label]))
  },
  actions: {
    apply(r: ModemsResponse) {
      this.list = r.modems || []
      this.detected = r.detected || []
      this.limit = r.limit || 8
      this.loaded = true
      this.error = ''
    },
    async refresh() {
      this.loading = true
      try {
        this.apply(await apiGet<ModemsResponse>('/modems'))
      } catch (e: any) {
        this.error = e?.message || '模组列表读取失败'
      } finally {
        this.loading = false
      }
    },
    select(id: string) {
      this.selected = id
      try { localStorage.setItem(KEY, id) } catch { /* ignore */ }
    },
    async change(action: 'add' | 'update' | 'delete', body: Record<string, unknown>) {
      const r = await apiPost<ModemsResponse & { id: string }>(`/modems/${action}`, body)
      this.apply(r)
      return r
    },
    /** `path` with the current modem named, when there is more than one; unchanged with a single modem. */
    scoped(path: string, id?: string): string {
      if (!this.multiple && !id) return path
      return path + (path.includes('?') ? '&' : '?') + 'device=' + encodeURIComponent(id || this.currentId)
    },
    /** Request body that names the current modem, when there is more than one. */
    body<T extends Record<string, unknown>>(value: T, id?: string): T {
      return this.multiple || id ? { ...value, device: id || this.currentId } : value
    }
  }
})
