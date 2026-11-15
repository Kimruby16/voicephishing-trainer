// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CallRecording, recordingIdentity, restoreRecordings } from './callRecording.ts'

const KEY = 'vpt.v3.pending-recordings'
const active: CallRecording[] = []
const response = (status: string) => ({ ok: true, json: async () => ({ status, record: status === 'saved' ? { schemaVersion: 3 } : undefined }) })
const fetchMock = vi.fn()
const flush = async () => { for (let i = 0; i < 16; i++) await Promise.resolve() }
beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-11-15T10:00:00+09:00'))
  localStorage.clear()
  fetchMock.mockReset().mockImplementation(async (_url, options) => response(options.method === 'GET' ? 'saved' : 'processing'))
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { active.splice(0).forEach((record) => record.dispose()); vi.unstubAllGlobals(); vi.useRealTimers() })
function begin() {
  const now = Date.now()
  const notify = vi.fn()
  const record = CallRecording.begin({ trainingId: crypto.randomUUID(), recordToken: 'a'.repeat(64), serverTimeUnixMs: now + 5100 }, now, now + 200, notify)
  active.push(record)
  return { record, notify }
}
const finishRequests = () => fetchMock.mock.calls.filter(([url]) => url.endsWith('/finish'))

it('keeps the anonymous ID stable across calls and supplies real web build metadata', async () => {
  const first = await recordingIdentity()
  const second = await recordingIdentity()
  expect(first.userId).toBe(second.userId)
  expect(first.userId).toMatch(/^[a-f0-9-]{36}$/)
  expect(first.client).toMatchObject({ platform: 'web', buildType: 'dev', appVersion: '0.0.0' })
})

it('corrects raw OS button time, submits an immutable finish once, and clears pending state only after saving', async () => {
  const { record } = begin()
  vi.advanceTimersByTime(1000)
  const nativePressedAt = Date.now() - 80
  record.mark(nativePressedAt)
  record.mark()
  record.finish('trainee_hangup')
  record.finish('error')
  record.mark()
  await flush()
  expect(finishRequests()).toHaveLength(1)
  const body = JSON.parse(finishRequests()[0][1].body)
  expect(body.endReason).toBe('trainee_hangup')
  expect(body.clockUncertaintyMs).toBe(100)
  expect(body.buttonPressEvents).toEqual([
    { eventId: 'P1', pressedAtUnixMs: nativePressedAt + 5000 },
    { eventId: 'P2', pressedAtUnixMs: Date.now() + 5000 },
  ])
  expect(JSON.parse(localStorage.getItem(KEY)!)).toHaveLength(1)
  await vi.advanceTimersByTimeAsync(1500)
  expect(record.status.status).toBe('saved')
  expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual([])
})

it('retains a failed upload and retries exactly the same events and end time', async () => {
  const { record } = begin()
  fetchMock.mockRejectedValueOnce(new Error('offline'))
  record.mark()
  record.finish('error')
  await flush()
  expect(record.status.status).toBe('error')
  const original = finishRequests()[0][1].body
  vi.advanceTimersByTime(30_000)
  await record.retry()
  expect(finishRequests()).toHaveLength(2)
  expect(finishRequests()[1][1].body).toBe(original)
  await vi.advanceTimersByTimeAsync(1500)
  expect(record.status.status).toBe('saved')
})

it('restores an abrupt interruption using the last heartbeat, not the later page-visit time', async () => {
  const { record } = begin()
  vi.advanceTimersByTime(5000)
  const lastHeartbeat = JSON.parse(localStorage.getItem(KEY)!)[0].lastActivityUnixMs
  record.dispose()
  vi.advanceTimersByTime(3600_000)
  active.push(...restoreRecordings())
  await flush()
  const body = JSON.parse(finishRequests()[0][1].body)
  expect(body.endReason).toBe('interrupted')
  expect(body.endedAtUnixMs).toBe(lastHeartbeat)
  expect(body.clockUncertaintyMs).toBe(5100)
})

it('rejects a successful HTTP response without a valid processing status', async () => {
  const { record } = begin()
  fetchMock.mockResolvedValue({ ok: true, json: async () => ({}) })
  record.finish('error')
  await flush()
  expect(record.status.status).toBe('error')
})
