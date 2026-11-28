import { defineStore } from 'pinia'
import { apiGet, apiPost, setAuthProvider, setUnauthorizedHandler, ApiError } from '../services/api'

interface SessionInfo {
  authenticated: boolean
  username?: string
  csrf?: string
  version?: string
}

export const useAuthStore = defineStore('auth', {
  state: () => ({
    ready: false,
    authenticated: false,
    username: '',
    csrf: '',
    version: ''
  }),
  actions: {
    async boot() {
      try {
        const s = await apiGet<SessionInfo>('/session')
        this.authenticated = !!s.authenticated
        this.username = s.username || ''
        this.csrf = s.csrf || ''
        this.version = s.version || ''
      } catch {
        this.authenticated = false
      } finally {
        this.ready = true
      }
    },
    async login(username: string, password: string, remember: boolean) {
      const s = await apiPost<SessionInfo>('/login', { username, password, remember })
      this.authenticated = true
      this.username = s.username || username
      this.csrf = s.csrf || ''
      this.version = s.version || ''
      return s
    },
    async logout() {
      try {
        await apiPost('/logout', {})
      } catch { /* ignore */ }
      this.clear()
    },
    async changePassword(current: string, next: string, confirm: string) {
      await apiPost('/password', { current_password: current, new_password: next, confirm_password: confirm })
      this.clear()
    },
    clear() {
      this.authenticated = false
      this.username = ''
      this.csrf = ''
    }
  }
})

export function wireAuth(store: ReturnType<typeof useAuthStore>) {
  setAuthProvider({
    get csrf() { return store.csrf }
  })
  setUnauthorizedHandler(() => {
    if (store.authenticated) {
      store.clear()
      if (!location.pathname.startsWith('/login')) {
        location.href = '/login?redirect=' + encodeURIComponent(location.pathname + location.search)
      }
    }
  })
}

export { ApiError }
