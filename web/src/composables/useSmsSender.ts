import { ref } from 'vue'
import { apiPost } from '../services/api'
import { draftIdFor, nextSendDraft, type SendTarget } from '../utils/sendDraft'

export interface SmsSendOutcome {
  id?: string
  status?: string
  detail?: string
  error?: boolean
  message?: string
}

export function useSmsSender() {
  const draft = ref<SendTarget | null>(null)
  const sending = ref(false)
  const pending = ref<(SendTarget & { detail: string }) | null>(null)
  // Unconfirmed sends survive a switch to another conversation, but never leave this page.
  const unresolved = new Map<string, SendTarget>()
  const key = (number: string, body: string, device?: string) => JSON.stringify([device, number, body])

  async function deliver(number: string, body: string, device?: string): Promise<SmsSendOutcome> {
    if (sending.value) return { error: true, message: '正在提交短信' }
    const k = key(number, body, device)
    const id = draftIdFor(unresolved.get(k) ?? null, number, body, device)
    draft.value = { id, number, body, device }
    unresolved.set(k, draft.value)
    sending.value = true
    try {
      const r = await apiPost<{ id: string; status: string; detail?: string }>('/sms/send', {
        id, number, body, ...(device ? { device } : {})
      })
      if (r?.id !== id || !['queued', 'submitted', 'delivered', 'failed', 'delivery_failed', 'unknown', 'sending'].includes(r.status)) {
        throw new Error('无法确认短信提交结果')
      }
      const next = nextSendDraft({ id, text: body }, { status: r.status })
      draft.value = { id: next.id, number, body: next.text, device }
      if (r.status === 'unknown' || r.status === 'sending') {
        pending.value = { id, number, body, detail: r.detail || '', device }
      } else {
        unresolved.delete(k)
        pending.value = null
      }
      return { id, status: r.status, detail: r.detail }
    } catch (e: any) {
      return { error: true, message: e?.message || '发送失败' }
    } finally {
      sending.value = false
    }
  }

  function discard() {
    if (pending.value) {
      const { number, body, device } = pending.value
      unresolved.delete(key(number, body, device))
    }
    pending.value = null
    draft.value = null
  }

  return { draft, sending, pending, deliver, discard }
}
