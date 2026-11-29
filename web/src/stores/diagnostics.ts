import { defineStore } from 'pinia'
import { apiGet } from '../services/api'
import type { DiagnosticsLike } from '../utils/features'
import { derivePill, type Pill } from '../utils/pill'
import { useModemsStore } from './modems'

export const useDiagnosticsStore = defineStore('diagnostics', {
  state: () => ({
    data: null as DiagnosticsLike | null,
    error: '',
    loading: false,
    lastSuccessAt: 0
  }),
  getters: {
    statusPill(state): Pill {
      return derivePill(state.data, state.error)
    }
  },
  actions: {
    /** State of the current modem (the one picked in the header when there are several). */
    async refresh() {
      const modems = useModemsStore()
      const asked = modems.currentId
      this.loading = true
      try {
        const d = await apiGet<DiagnosticsLike>(modems.scoped('/diagnostics'))
        if (asked !== modems.currentId) return   // the modem was switched while this was on its way
        this.data = d
        this.error = ''
        this.lastSuccessAt = Date.now()
      } catch (e: any) {
        this.error = e?.message || '状态读取失败'
        if (!this.data) this.data = null
      } finally {
        this.loading = false
      }
    },
    /** Forget what is shown (after switching to another modem) and read again. */
    async reset() {
      this.data = null
      this.error = ''
      await this.refresh()
    }
  }
})
