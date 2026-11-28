export class ApiError extends Error {
  status: number
  retryAfter?: number
  constructor(message: string, status: number, retryAfter?: number) {
    super(message)
    this.status = status
    this.retryAfter = retryAfter
  }
}

let onUnauthorized: (() => void) | null = null
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn
}

function csrfToken(): string {
  return authProvider?.csrf || ''
}

interface AuthProvider {
  csrf: string
}
let authProvider: AuthProvider | null = null
export function setAuthProvider(p: AuthProvider | null) {
  authProvider = p
}

export async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  let payload: string | undefined
  if (method !== 'GET') {
    headers['Content-Type'] = 'application/json'
    if (path !== '/login') headers['X-CSRF-Token'] = csrfToken()
    payload = JSON.stringify(body ?? {})
  }
  let res: Response
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      body: payload,
      credentials: 'same-origin'
    })
  } catch {
    throw new ApiError('网络请求失败，请检查连接', 0)
  }
  if (res.status === 401) {
    let msg = path === '/login' ? '用户名或密码不正确' : '登录状态已失效，请重新登录'
    try {
      const j = await res.json()
      if (j?.error) msg = j.error
    } catch { /* non-JSON body */ }
    if (path !== '/login') onUnauthorized?.()
    throw new ApiError(msg, 401)
  }
  if (res.status === 429) {
    let msg = '请求过于频繁，请稍后再试'
    let retryAfter: number | undefined
    try {
      const text = await res.text()
      try {
        const j = JSON.parse(text)
        msg = j.error || msg
        retryAfter = typeof j.retry_after === 'number' ? j.retry_after : undefined
      } catch {
        // nginx HTML 429 body — keep default message
      }
    } catch { /* ignore */ }
    throw new ApiError(msg, 429, retryAfter)
  }
  const text = await res.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    if (!res.ok) throw new ApiError(`请求失败（HTTP ${res.status}）`, res.status)
    throw new ApiError('服务器返回了无法解析的内容', res.status)
  }
  if (!res.ok) {
    throw new ApiError(data?.error || `请求失败（HTTP ${res.status}）`, res.status)
  }
  return data as T
}

export function apiGet<T = any>(path: string) {
  return api<T>('GET', path)
}
export function apiPost<T = any>(path: string, body: unknown = {}) {
  return api<T>('POST', path, body)
}
