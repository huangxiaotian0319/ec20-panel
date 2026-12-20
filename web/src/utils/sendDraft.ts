export interface SendDraft {
  id: string
  text: string
}

export interface SendOutcome {
  status?: string
  error?: boolean
}

function newSmsId(): string {
  const bytes = new Uint8Array(16)
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    crypto.getRandomValues(bytes)
  } else {
    for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256)
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

export interface SendTarget { id: string; number: string; body: string; device?: string }

/** The id to send with: the previous one only for a retry of the very same message through the same modem. */
export function draftIdFor(prev: SendTarget | null, number: string, body: string, device?: string): string {
  if (prev && prev.number === number && prev.body === body && (prev.device || '') === (device || '')) return prev.id
  return newSmsId()
}

export function nextSendDraft(draft: SendDraft, outcome: SendOutcome): SendDraft {
  if (outcome.error) return { id: draft.id, text: draft.text }
  switch (outcome.status) {
    case 'submitted':
    case 'queued':
    case 'delivered':
      return { id: newSmsId(), text: '' }
    case 'failed':
    case 'delivery_failed':
      return { id: newSmsId(), text: draft.text }
    default:
      return { id: draft.id, text: draft.text }
  }
}
