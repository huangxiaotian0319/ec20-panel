import { afterEach, expect, it, vi } from 'vitest'
import { useSmsSender } from '../src/composables/useSmsSender'

afterEach(() => { vi.unstubAllGlobals() })

it('retries a lost or invalid response with one id until the outcome is known', async () => {
  const ids: string[] = []
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
    const { id } = JSON.parse(String(init.body))
    ids.push(id)
    if (ids.length === 1) throw new Error('disconnected')
    if (ids.length === 2) return new Response('bad gateway')
    if (ids.length === 3) return Response.json({ id: 'wrong', status: 'queued' })
    return Response.json({ id, status: ['unknown', 'sending', 'failed', 'submitted'][ids.length - 4] })
  })
  const sender = useSmsSender()
  const send = () => sender.deliver('10086', 'YE', 'quectel1')
  for (let i = 0; i < 3; i++) expect((await send()).error).toBe(true)
  for (const status of ['unknown', 'sending', 'failed']) {
    expect((await send()).status).toBe(status)
    expect(sender.draft.value?.body).toBe('YE')
  }
  expect(new Set(ids).size).toBe(1)
  expect((await send()).status).toBe('submitted')
  expect(ids[6]).not.toBe(ids[0])
  expect(sender.draft.value?.body).toBe('')
})

it('does not issue overlapping submissions or mix the modem of an in-flight draft', async () => {
  const post = vi.fn(async (_url: string, init: RequestInit) => Response.json({ ...JSON.parse(String(init.body)), status: 'unknown' }))
  vi.stubGlobal('fetch', post)
  const sender = useSmsSender()
  const first = sender.deliver('10086', 'YE', 'quectel0')
  const second = sender.deliver('10010', 'CX', 'quectel1')
  await Promise.all([first, second])
  expect(post).toHaveBeenCalledTimes(1)
  expect(sender.pending.value).toMatchObject({ number: '10086', device: 'quectel0', body: 'YE' })
  const firstId = sender.draft.value?.id
  await sender.deliver('10086', 'YE', 'quectel1')
  expect(sender.draft.value?.id).not.toBe(firstId)
  await sender.deliver('10086', 'YE', 'quectel0')
  expect(sender.draft.value?.id).toBe(firstId)
  sender.discard()
  await sender.deliver('10086', 'YE', 'quectel0')
  expect(sender.draft.value?.id).not.toBe(firstId)
})
