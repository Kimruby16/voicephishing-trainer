import { useCallback, useEffect, useRef, useState } from 'react'
import { Room, RoomEvent, Track } from 'livekit-client'
import { CallRecording, recordingIdentity, restoreRecordings, type EndReason, type RecordStatus } from '../lib/callRecording.ts'

export type CallConnectionStatus = 'idle' | 'connecting' | 'waiting-agent' | 'connected' | 'reconnecting' | 'error'

type Connection = {
  room: Room
  abort: AbortController
  audio: Set<HTMLMediaElement>
  agentTimer?: ReturnType<typeof setTimeout>
  resolveAudio: (ready: boolean) => void
  ready: boolean
}

function dispose(connection: Connection) {
  connection.abort.abort()
  clearTimeout(connection.agentTimer)
  connection.resolveAudio(false)
  connection.room.removeAllListeners()
  for (const element of connection.audio) element.remove()
  // true also stops the microphone track and releases the device.
  void connection.room.disconnect(true).catch(() => {})
}

function connectionMessage(error: unknown): string {
  // DOMException can originate from a different realm than Error (for example a WebView).
  if (error && typeof error === 'object' && 'name' in error) {
    if (error.name === 'NotAllowedError' || error.name === 'PermissionDeniedError') return '마이크 권한을 허용한 뒤 다시 연결해 주세요.'
    if (error.name === 'NotFoundError') return '마이크를 찾을 수 없습니다. 입력 장치를 확인해 주세요.'
    if (error.name === 'NotReadableError') return '마이크를 사용할 수 없습니다. 다른 앱에서 사용 중인지 확인해 주세요.'
    if (error.name === 'TimeoutError') return '통화 서버의 응답이 늦습니다. 잠시 후 다시 시도해 주세요.'
  }
  return '통화에 연결하지 못했습니다. 네트워크와 통화 서버 설정을 확인해 주세요.'
}

export function useLiveKitCall(onConnectionLost: () => void) {
  const current = useRef<Connection | null>(null)
  const recording = useRef<CallRecording | null>(null)
  const onLost = useRef(onConnectionLost)
  useEffect(() => { onLost.current = onConnectionLost }, [onConnectionLost])
  const [status, setStatus] = useState<CallConnectionStatus>('idle')
  const [error, setError] = useState<string | null>(null)
  const [muted, setMuted] = useState(false)
  const [mutePending, setMutePending] = useState(false)
  const [needsAudio, setNeedsAudio] = useState(false)
  const [recordStatus, setRecordStatus] = useState<RecordStatus>({ status: 'idle' })

  useEffect(() => {
    const restored = restoreRecordings()
    const pageHide = () => recording.current?.finish('interrupted')
    window.addEventListener('pagehide', pageHide)
    return () => {
      window.removeEventListener('pagehide', pageHide)
      for (const entry of restored) entry.dispose()
    }
  }, [])

  useEffect(() => () => {
    const connection = current.current
    current.current = null
    recording.current?.finish('interrupted')
    recording.current?.dispose()
    if (connection) dispose(connection)
  }, [])

  const disconnect = useCallback((endReason: EndReason = 'interrupted') => {
    const connection = current.current
    current.current = null
    recording.current?.finish(endReason)
    if (connection) dispose(connection)
    setStatus('idle')
    setMuted(false)
    setMutePending(false)
    setNeedsAudio(false)
  }, [])

  const connect = async (scenarioId: string): Promise<boolean> => {
    if (current.current) return false
    if (!navigator.mediaDevices?.getUserMedia) {
      setError('마이크를 사용할 수 없습니다. HTTPS 또는 localhost에서 열어 주세요.')
      setStatus('error')
      return false
    }
    const room = new Room({
      audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    let resolveAudio!: (ready: boolean) => void
    const audioReady = new Promise<boolean>((resolve) => { resolveAudio = resolve })
    const connection: Connection = { room, abort: new AbortController(), audio: new Set(), resolveAudio, ready: false }
    current.current = connection
    setStatus('connecting')
    setError(null)
    setMuted(false)
    setMutePending(false)
    setNeedsAudio(false)
    const active = () => current.current === connection
    const fail = (message: string) => {
      if (!active()) return
      current.current = null
      recording.current?.finish('error')
      dispose(connection)
      setError(message)
      setStatus('error')
      onLost.current()
    }

    room
      .on(RoomEvent.TrackSubscribed, (track) => {
        if (!active() || track.kind !== Track.Kind.Audio) return
        const element = track.attach()
        element.hidden = true
        document.body.append(element)
        connection.audio.add(element)
        resolveAudio(true)
      })
      .on(RoomEvent.TrackUnsubscribed, (track) => {
        for (const element of track.detach()) {
          element.remove()
          connection.audio.delete(element)
        }
      })
      .on(RoomEvent.AudioPlaybackStatusChanged, () => {
        if (active()) setNeedsAudio(!room.canPlaybackAudio)
      })
      .on(RoomEvent.Reconnecting, () => { if (active() && connection.ready) setStatus('reconnecting') })
      .on(RoomEvent.Reconnected, () => { if (active() && connection.ready) setStatus('connected') })
      .on(RoomEvent.ParticipantDisconnected, () => {
        if (connection.ready && room.remoteParticipants.size === 0) fail('훈련 상대와의 연결이 끊어졌습니다. 다시 연결해 주세요.')
      })
      .on(RoomEvent.Disconnected, () => fail('통화 연결이 끊어졌습니다. 네트워크를 확인하고 다시 연결해 주세요.'))

    // Start in the accept/retry click handler; some browsers still need the explicit playback button.
    void room.startAudio().catch(() => { if (active()) setNeedsAudio(true) })

    try {
      const base = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
      const identity = await recordingIdentity()
      if (!active()) return false
      const requestAt = Date.now()
      const response = await fetch(`${base}/api/livekit/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scenarioId, ...identity }),
        signal: AbortSignal.any([connection.abort.signal, AbortSignal.timeout(10_000)]),
      })
      if (!active()) return false
      const data = await response.json().catch(() => null)
      const responseAt = Date.now()
      if (!response.ok) {
        fail(typeof data?.error === 'string' ? data.error : '통화 서버에서 접속 정보를 받지 못했습니다.')
        return false
      }
      if (typeof data?.serverUrl !== 'string' || typeof data?.participantToken !== 'string') throw new Error('Invalid token response')
      recording.current?.dispose()
      recording.current = CallRecording.begin(data.recording, requestAt, responseAt, setRecordStatus)
      await room.connect(data.serverUrl, data.participantToken)
      if (!active()) return false
      const microphone = await room.localParticipant.setMicrophoneEnabled(true)
      if (!active()) {
        // Permission may be granted after hangup; stop any track created by that late completion.
        microphone?.track?.stop()
        void room.disconnect(true).catch(() => {})
        return false
      }
      setStatus('waiting-agent')
      connection.agentTimer = setTimeout(() => fail('훈련 상대가 응답하지 않습니다. 서버에서 음성 에이전트가 실행 중인지 확인해 주세요.'), 30_000)
      if (!await audioReady || !active()) return false
      clearTimeout(connection.agentTimer)
      connection.ready = true
      setStatus('connected')
      setNeedsAudio(!room.canPlaybackAudio)
      return true
    } catch (cause) {
      if (active()) fail(connectionMessage(cause))
      return false
    }
  }

  const toggleMute = async () => {
    const connection = current.current
    if (!connection?.ready || mutePending) return
    setMutePending(true)
    try {
      const enabled = !connection.room.localParticipant.isMicrophoneEnabled
      await connection.room.localParticipant.setMicrophoneEnabled(enabled)
      if (current.current === connection) setMuted(!enabled)
    } catch {
      if (current.current === connection) {
        setError('마이크 상태를 변경하지 못했습니다. 마이크 권한을 확인해 주세요.')
        current.current = null
        recording.current?.finish('error')
        dispose(connection)
        setStatus('error')
        onLost.current()
      }
    } finally {
      if (current.current === connection) setMutePending(false)
    }
  }

  const startAudio = () => {
    const connection = current.current
    if (!connection) return
    void connection.room.startAudio()
      .then(() => { if (current.current === connection) setNeedsAudio(!connection.room.canPlaybackAudio) })
      .catch(() => { if (current.current === connection) setNeedsAudio(true) })
  }

  const markSuspicion = (pressedAtDeviceUnixMs?: number) => recording.current?.mark(pressedAtDeviceUnixMs)
  const retryRecord = () => recording.current?.retry()
  return { status, error, muted, mutePending, needsAudio, connect, disconnect, toggleMute, startAudio,
    recordStatus, markSuspicion, retryRecord }
}
