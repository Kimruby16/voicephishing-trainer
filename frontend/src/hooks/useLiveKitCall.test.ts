// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createElement, type ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { useLiveKitCall } from './useLiveKitCall.ts'
import { useTrainingFlow } from './useTrainingFlow.ts'

const mocks = vi.hoisted(() => ({ rooms: [] as any[], fetch: vi.fn(), microphone: vi.fn() }))
vi.mock('livekit-client', () => ({
  Track: { Kind: { Audio: 'audio' } },
  RoomEvent: Object.fromEntries(['TrackSubscribed', 'TrackUnsubscribed', 'AudioPlaybackStatusChanged', 'Reconnecting', 'Reconnected', 'ParticipantDisconnected', 'Disconnected'].map((name) => [name, name])),
  Room: class {
    listeners = new Map<string, (...args: any[]) => void>()
    remoteParticipants = new Map()
    canPlaybackAudio = true
    localParticipant = { isMicrophoneEnabled: true, setMicrophoneEnabled: mocks.microphone }
    connect = vi.fn().mockResolvedValue(undefined)
    disconnect = vi.fn().mockResolvedValue(undefined)
    startAudio = vi.fn().mockResolvedValue(undefined)
    constructor() { mocks.rooms.push(this) }
    on(event: string, handler: (...args: any[]) => void) { this.listeners.set(event, handler); return this }
    removeAllListeners() { this.listeners.clear() }
    emit(event: string, ...args: any[]) { this.listeners.get(event)?.(...args) }
  },
}))

const tokenResponse = () => ({ ok: true, json: async () => ({ serverUrl: 'wss://test.livekit.cloud', participantToken: 'test-token',
  recording: { trainingId: crypto.randomUUID(), recordToken: 'a'.repeat(64), serverTimeUnixMs: Date.now() } }) })
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve() }

beforeEach(() => {
  vi.useFakeTimers()
  mocks.rooms.length = 0
  localStorage.clear()
  mocks.fetch.mockReset().mockImplementation(async (url: string) => url.endsWith('/api/livekit/token')
    ? tokenResponse() : { ok: true, json: async () => ({ status: 'processing' }) })
  mocks.microphone.mockReset().mockResolvedValue(undefined)
  vi.stubGlobal('fetch', mocks.fetch)
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: vi.fn() } })
})
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers() })

async function readyCall() {
  const lost = vi.fn()
  const hook = renderHook(() => useLiveKitCall(lost))
  let attempt!: Promise<boolean>
  await act(async () => { attempt = hook.result.current.connect('scenario-prosecutor-01'); await flush() })
  const room = mocks.rooms[0]
  const element = document.createElement('audio')
  const track = { kind: 'audio', attach: () => element, detach: () => [element] }
  await act(async () => { room.emit('TrackSubscribed', track); await attempt })
  return { ...hook, room, lost, element, attempt }
}

describe('LiveKit call lifecycle', () => {
  it('waits for agent audio, publishes microphone, plays remote audio, and releases both on hangup', async () => {
    const { result, room, element, attempt } = await readyCall()
    expect(await attempt).toBe(true)
    expect(result.current.status).toBe('connected')
    expect(mocks.microphone).toHaveBeenCalledWith(true)
    expect(JSON.parse(mocks.fetch.mock.calls[0][1].body)).toMatchObject({ scenarioId: 'scenario-prosecutor-01',
      client: { platform: 'web', buildType: 'dev' } })
    expect(element.isConnected).toBe(true)
    act(() => result.current.disconnect())
    expect(room.disconnect).toHaveBeenCalledWith(true)
    expect(element.isConnected).toBe(false)
    expect(result.current.status).toBe('idle')
  })

  it('aborts token fetch on unmount and never connects or publishes late', async () => {
    let resolve!: (response: unknown) => void
    mocks.fetch.mockImplementation(() => new Promise((done) => { resolve = done }))
    const { result, unmount } = renderHook(() => useLiveKitCall(vi.fn()))
    let attempt!: Promise<boolean>
    await act(async () => { attempt = result.current.connect('scenario-prosecutor-01'); await flush() })
    const signal = mocks.fetch.mock.calls[0][1].signal as AbortSignal
    unmount()
    expect(signal.aborted).toBe(true)
    resolve(tokenResponse())
    expect(await attempt).toBe(false)
    expect(mocks.rooms[0].connect).not.toHaveBeenCalled()
    expect(mocks.microphone).not.toHaveBeenCalled()
  })

  it('fails instead of starting a silent training when the agent never publishes audio', async () => {
    const lost = vi.fn()
    const { result } = renderHook(() => useLiveKitCall(lost))
    let attempt!: Promise<boolean>
    await act(async () => { attempt = result.current.connect('scenario-prosecutor-01'); await flush() })
    expect(result.current.status).toBe('waiting-agent')
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); await attempt })
    expect(result.current.error).toContain('에이전트')
    expect(result.current.status).toBe('error')
    expect(lost).toHaveBeenCalledOnce()
    expect(mocks.rooms[0].disconnect).toHaveBeenCalledWith(true)
  })

  it('stops a microphone granted after the user has already cancelled', async () => {
    let grant!: (publication: unknown) => void
    mocks.microphone.mockImplementationOnce(() => new Promise((resolve) => { grant = resolve }))
    const { result } = renderHook(() => useLiveKitCall(vi.fn()))
    let attempt!: Promise<boolean>
    await act(async () => { attempt = result.current.connect('scenario-prosecutor-01'); await flush() })
    act(() => result.current.disconnect())
    const stop = vi.fn()
    await act(async () => { grant({ track: { stop } }); expect(await attempt).toBe(false) })
    expect(stop).toHaveBeenCalledOnce()
    expect(result.current.status).toBe('idle')
  })

  it('reports permission denial and allows retry with a fresh room', async () => {
    mocks.microphone.mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'))
    const { result } = renderHook(() => useLiveKitCall(vi.fn()))
    await act(async () => { expect(await result.current.connect('scenario-prosecutor-01')).toBe(false) })
    expect(result.current.error).toContain('마이크 권한')
    let attempt!: Promise<boolean>
    await act(async () => { attempt = result.current.connect('scenario-prosecutor-01'); await flush() })
    expect(mocks.rooms).toHaveLength(2)
    await act(async () => { result.current.disconnect(); await attempt })
  })

  it('preserves server setup errors without attempting LiveKit', async () => {
    mocks.fetch.mockResolvedValue({ ok: false, json: async () => ({ error: '서버의 LiveKit URL과 API 키 설정을 확인해 주세요.' }) })
    const { result } = renderHook(() => useLiveKitCall(vi.fn()))
    await act(async () => { expect(await result.current.connect('scenario-prosecutor-01')).toBe(false) })
    expect(result.current.error).toContain('API 키')
    expect(mocks.rooms[0].connect).not.toHaveBeenCalled()
  })

  it('mutes the real microphone and cleans up on an unexpected disconnect', async () => {
    const { result, room, element, lost } = await readyCall()
    await act(async () => { await result.current.toggleMute() })
    expect(mocks.microphone).toHaveBeenLastCalledWith(false)
    expect(result.current.muted).toBe(true)
    act(() => room.emit('Reconnecting'))
    expect(result.current.status).toBe('reconnecting')
    act(() => room.emit('Reconnected'))
    expect(result.current.status).toBe('connected')
    act(() => room.emit('Disconnected'))
    expect(result.current.status).toBe('error')
    expect(lost).toHaveBeenCalledOnce()
    expect(element.isConnected).toBe(false)
    const finished = mocks.fetch.mock.calls.find(([url]) => url.endsWith('/finish'))
    expect(JSON.parse(finished![1].body).endReason).toBe('error')
  })
})

function TrainingRouter({ children }: { children: ReactNode }) {
  return createElement(MemoryRouter, { initialEntries: [{ pathname: '/training', state: { startTraining: true } }] }, children)
}

describe('training flow with LiveKit', () => {
  it('prevents duplicate accepts and never starts a timer after cancelling a connection', async () => {
    const { result } = renderHook(() => useTrainingFlow(), { wrapper: TrainingRouter })
    let first!: Promise<void>
    await act(async () => {
      first = result.current.accept()
      await result.current.accept()
      await flush()
    })
    expect(mocks.rooms).toHaveLength(1)
    expect(result.current.session?.phase).toBe('connecting')
    expect(result.current.connectedAt).toBeNull()
    await act(async () => { result.current.quit(); await first })
    expect(result.current.session?.phase).toBe('paused')
    expect(result.current.connectedAt).toBeNull()
    expect(mocks.rooms[0].disconnect).toHaveBeenCalledWith(true)
  })

  it('starts training on agent audio and disconnects before showing the completed result', async () => {
    const { result } = renderHook(() => useTrainingFlow(), { wrapper: TrainingRouter })
    let accepted!: Promise<void>
    await act(async () => { accepted = result.current.accept(); await flush() })
    const room = mocks.rooms[0]
    await act(async () => {
      room.emit('TrackSubscribed', { kind: 'audio', attach: () => document.createElement('audio') })
      await accepted
    })
    expect(result.current.session?.phase).toBe('calling')
    expect(result.current.connectedAt).toBeTypeOf('number')
    await act(async () => { await vi.advanceTimersByTimeAsync(55_000) })
    expect(result.current.session?.phase).toBe('ended')
    expect(room.disconnect).toHaveBeenCalledWith(true)
    await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
    expect(result.current.session?.phase).toBe('result')
    expect(result.current.call.recordStatus.status).toBe('processing')
    const finished = mocks.fetch.mock.calls.find(([url]) => url.endsWith('/finish'))
    expect(JSON.parse(finished![1].body).endReason).toBe('interrupted')
    expect(localStorage.getItem('vpt.v1.results')).toBeNull()
  })

  it('preserves every raw press outside the old RF windows and saves manual hangup without scoring', async () => {
    const { result } = renderHook(() => useTrainingFlow(), { wrapper: TrainingRouter })
    let accepted!: Promise<void>
    await act(async () => { accepted = result.current.accept(); await flush() })
    await act(async () => {
      mocks.rooms[0].emit('TrackSubscribed', { kind: 'audio', attach: () => document.createElement('audio') })
      await accepted
      await vi.advanceTimersByTimeAsync(1000) // Before the former first RF window (3s).
    })
    act(() => { result.current.markRedFlag(); result.current.markRedFlag() })
    await act(async () => { result.current.quit(); await flush() })
    const finished = mocks.fetch.mock.calls.find(([url]) => url.endsWith('/finish'))
    const body = JSON.parse(finished![1].body)
    expect(body.endReason).toBe('trainee_hangup')
    expect(body.buttonPressEvents.map((event: { eventId: string }) => event.eventId)).toEqual(['P1', 'P2'])
    expect(result.current.session?.foundRedFlags).toEqual([])
    expect(localStorage.getItem('vpt.v1.results')).toBeNull()
  })
})
