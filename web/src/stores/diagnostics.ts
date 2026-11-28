import { defineStore } from 'pinia'
import { apiGet } from '../services/api'
import type { DiagnosticsLike } from '../utils/features'
import { derivePill, type Pill } from '../utils/pill'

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
    async refresh() {
      this.loading = true
      try {
        const d = await apiGet<DiagnosticsLike>('/diagnostics')
        this.data = d
        this.error = ''
        this.lastSuccessAt = Date.now()
      } catch (e: any) {
        this.error = e?.message || '状态读取失败'
        if (!this.data) this.data = null
      } finally {
        this.loading = false
      }
    }
  }
})
