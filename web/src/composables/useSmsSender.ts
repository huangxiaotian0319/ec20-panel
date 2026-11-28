import { ref } from 'vue'
import { apiPost } from '../services/api'
import { draftIdFor, nextSendDraft, type SendTarget } from '../utils/sendDraft'

export interface SmsSendOutcome {
  status?: string
  detail?: string
  error?: boolean
  message?: string
}

export function useSmsSender() {
  const draft = ref<SendTarget | null>(null)
  const sending = ref(false)
  const pending = ref<{ number: string; body: string; detail: string } | null>(null)

  function ensureDraft(number: string, body: string) {
    draft.value = { id: draftIdFor(draft.value, number, body), number, body }
  }

  async function deliver(number: string, body: string): Promise<SmsSendOutcome> {
    ensureDraft(number, body)
    sending.value = true
    try {
      const r = await apiPost<{ id: string; status: string; detail?: string }>('/sms/send', {
        id: draft.value!.id, number, body
      })
      const next = nextSendDraft({ id: draft.value!.id, text: body }, { status: r.status })
      draft.value = { id: next.id, number, body: next.text }
      if (r.status === 'unknown' || r.status === 'sending') {
        pending.value = { number, body, detail: r.detail || '' }
      } else {
        pending.value = null
      }
      return { status: r.status, detail: r.detail }
    } catch (e: any) {
      return { error: true, message: e?.message || '发送失败' }
    } finally {
      sending.value = false
    }
  }

  function resend(): { number: string; body: string } | null {
    if (!pending.value) return null
    const { number, body } = pending.value
    pending.value = null
    draft.value = { id: draftIdFor(null, number, body), number, body }
    return { number, body }
  }

  function discard() {
    pending.value = null
    draft.value = null
  }

  return { draft, sending, pending, ensureDraft, deliver, resend, discard }
}
