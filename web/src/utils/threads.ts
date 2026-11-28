export interface SmsThreadLast {
  id?: string
  direction?: string
  created?: number
}

export interface SmsThreadLike {
  number: string
  last?: SmsThreadLast | null
}

export function isThreadUnread(thread: SmsThreadLike, lastSeen: number | undefined): boolean {
  const last = thread.last
  if (!last || last.direction !== 'in') return false
  const seen = lastSeen ?? 0
  return (last.created ?? 0) > seen
}

export function deleteThrough(
  thread: { last?: { created?: number } | null } | null | undefined,
  messages: { created?: number }[]
): number {
  let max = 0
  const candidates = [thread?.last?.created, ...messages.map(m => m.created)]
  for (const c of candidates) {
    if (typeof c === 'number' && c > max) max = c
  }
  return max
}
