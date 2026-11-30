import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { DisconnectReason, ParticipantEvent, Room, RoomEvent, Track, type RemoteParticipant } from 'livekit-client'
import { mockScenario } from '../mocks/scenario.ts'
import { saveResult } from '../lib/resultStorage.ts'
import { loadCollectedPda, loadProfile, loadProfileConsent, saveCollectedPda } from '../lib/settingsStorage.ts'
import { loadRingingScenario } from '../lib/callSchedule.ts'
import { canRetryEvaluation, isEvaluating, toResult } from '../lib/trainingResult.ts'
import { isNative, onRealCall, releaseLockScreen, stopRinging } from '../lib/native.ts'
import {
  cancelTraining,
  finishTraining,
  getTraining,
  prepareTraining,
  requestToken,
  retryTraining,
  serverNow,
  type ButtonPress,
  type CaptureTurn,
  type FinishBody,
  type NextScenario,
  type RecordingAccess,
  type ServerClock,
} from '../lib/api.ts'
import type { EndReason } from '../types/record.ts'
import type { TrainingPhase, TrainingResult, TrainingSession } from '../types/training.ts'

const ENDED_SCREEN_MS = 2000
// 통화 종료 화면에서 트는 안내 음성 (만든 방법: etc/additional-development/tutorial-audio/generate_notice.py)
const CALL_NOTICE_SRC = '/assets/audio/call-notice.mp3'
// 통화가 끊긴 직후에는 폰이 통화용 소리 설정에서 돌아오는 중이라 안내 음성이 잘려서, 잠시 기다렸다가 튼다.
const CALL_NOTICE_DELAY_MS = 3000
// 재생을 시작한 뒤 끝났다는 신호가 오지 않아도 이 시간이 지나면 넘어간다 (음성 약 3.2초)
const CALL_NOTICE_MAX_MS = 8000
const RESULT_POLL_MS = 2000
// 결과 조회가 연속으로 이만큼(약 30초) 실패하면 기다리지 않고 다시 시도할 수 있게 한다.
const RESULT_POLL_FAILURES = 15
const FINISH_ATTEMPTS = 3
const FINISH_RETRY_MS = 1000
const MAX_CALL_MS = 7.5 * 60_000
const MAX_CAPTURE_TURNS = 500
const MAX_TURN_CHARS = 4000

// scenario: 홈에서 시작할 때 서버에서 받아 온 시나리오. 없으면(알림으로 연 예약 전화) 예약할 때 받아 둔 시나리오.
export type TrainingStartState = { startTraining: true; scenario?: NextScenario }

// 동의하고 입력한 이름·생년월일. 동의하지 않았으면 서버에 보내지 않는다.
const consentedProfile = () => (loadProfileConsent() ? loadProfile() : null)

// 실제 통화(LiveKit 방)와 기록에 필요한 값. 화면에 그리지 않으므로 ref에 둔다.
type LiveCall = {
  room: Room
  clock: ServerClock
  access: RecordingAccess
  joined: boolean
  // 상대 음성 트랙을 구독한 뒤에만 버튼 입력을 받는다.
  agentReady: boolean
  buttons: ButtonPress[]
  startedAtUnixMs: number | null
  turns: Map<string, CaptureTurn>
  speaking: { startMs: number; endMs: number | null; used: boolean }[]
  // 에이전트가 속성으로 내보낸 수집 정보 { 'PDA-006': '수원시' }. 방이 지워지면 읽을 수 없어서 바뀔 때마다 복사해 둔다.
  collected: Record<string, string>
}

// 홈에서 navigate('/training', { state: { startTraining: true } })로 들어올 때만 세션을 만든다.
// 새로고침이나 주소 직접 입력이면 세션이 없어서 페이지가 홈으로 보낸다.
export function useTrainingFlow() {
  const location = useLocation()
  const navigate = useNavigate()
  // 이 통화의 시나리오. 홈에서 받아 온 값이 있으면 그것, 없으면 울린 예약 전화의 시나리오(없으면 기본 시나리오).
  // 수신·통화·종료 화면에는 모르는 번호처럼 이름 자리에 번호를 띄운다.
  const [scenario] = useState(() => {
    const ringing = (location.state as TrainingStartState | null)?.scenario ?? loadRingingScenario()
    return { ...mockScenario, id: ringing.scenarioId, callerName: ringing.callerNumber, callerNumber: '' }
  })

  const [session, setSession] = useState<TrainingSession | null>(() =>
    (location.state as TrainingStartState | null)?.startTraining
      ? { scenarioId: scenario.id, phase: 'incoming', startedAt: new Date().toISOString() }
      : null,
  )
  const [connectedAt, setConnectedAt] = useState<number | null>(null)
  const [endedAt, setEndedAt] = useState<number | null>(null)
  const [result, setResult] = useState<TrainingResult | null>(null)
  // 일시 오류로 평가하지 못한 결과면 true. 결과 화면에 "다시 평가하기"를 보여준다.
  const [retryable, setRetryable] = useState(false)
  // 끊을 때 보낸 종료 정보(/finish)가 서버에 저장됐는지. 저장돼야 결과를 기다릴 수 있다.
  const [finishState, setFinishState] = useState<'sending' | 'sent' | 'failed' | null>(null)
  const [access, setAccess] = useState<RecordingAccess | null>(null)
  const [callError, setCallError] = useState<string | null>(null)
  const callRef = useRef<LiveCall | null>(null)
  const accepting = useRef(false)
  // 훈련 화면이 떠 있는 동안만 true. 떠난 뒤 늦게 끝난 마이크 확인이 accept()를 불러도 통화를 걸지 않는다.
  const mounted = useRef(false)
  const finishBody = useRef<FinishBody | null>(null)
  // 수신 화면에서 미리 만든 기록. 받기가 가져가면 null로 비운다.
  const prepared = useRef<Promise<RecordingAccess> | null>(null)
  // 이 통화 준비에 보낸 수집 정보. 통화가 끝나면 새로 알아낸 정보가 쌓이므로, 결과 화면의 자세히 보기는 이 값을 다시 보낸다.
  const [knownPda] = useState(loadCollectedPda)

  // 시작 신호를 지워서 새로고침하면 세션이 다시 만들어지지 않게 한다.
  useEffect(() => {
    if (location.state) navigate('.', { replace: true, state: null })
  }, [location.state, navigate])

  // 앱: 훈련 화면을 벗어나면(거절·결과 확인·중단·뒤로가기 모두) 벨소리를 멈추고 잠금화면 위 표시를 해제한다.
  // 통화 중이었다면 방에서도 나간다.
  // (개발 서버의 StrictMode에서는 처음에 한 번 더 실행되지만, 그때는 아직 방이 없고 다시 마운트하며 mounted를 켠다)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      void stopRinging()
      void releaseLockScreen()
      accepting.current = false
      // 통화 중에 나가도 지금까지 받은 정보는 쌓는다 (동의·허용 항목 확인은 저장 함수가 한다).
      if (callRef.current) saveCollectedPda(callRef.current.collected)
      void callRef.current?.room.disconnect()
      callRef.current = null
    }
  }, [])

  const phase = session?.phase
  const incoming = phase === 'incoming'

  // 수신 화면이 떠 있는 동안 기록만 미리 만든다. 받기가 가져가지 않은 채 끝나면(거절·훈련 종료·떠남·StrictMode 재실행) 지운다.
  useEffect(() => {
    if (!incoming) return
    const shownAt = performance.now()
    const promise = prepareTraining(scenario.id, consentedProfile(), knownPda)
    prepared.current = promise
    promise.then(
      () => console.info('[timing]', '수신 화면 → 기록 준비', Math.round(performance.now() - shownAt)),
      () => {},
    )
    return () => {
      if (prepared.current !== promise) return
      prepared.current = null
      promise.then(cancelTraining).catch(() => {})
    }
  }, [incoming, scenario.id, knownPda])

  const setPhase = useCallback((next: TrainingPhase) => {
    setSession((prev) => (prev ? { ...prev, phase: next } : prev))
  }, [])

  // 앱에서 받은 전사를 종료 정보에 담아 저장한다.
  const endCall = useCallback(async (endReason: EndReason, showNotice: boolean) => {
    const call = callRef.current
    if (!call && !accepting.current) return
    accepting.current = false
    callRef.current = null
    setEndedAt(Date.now())
    const shouldFinish = call && (call.joined || call.agentReady || endReason === 'completed')
    setPhase(showNotice && shouldFinish ? 'ended' : 'paused')
    if (!call) return
    // 전사는 call에 다 모였으니 바로 나간다. /finish가 늦어도 상대 음성·마이크가 이어지지 않는다.
    void call.room.disconnect()
    // 끝까지 보내지 못해도 휴대폰에는 쌓는다. 동의하지 않았거나 허용 항목이 아니면 저장하지 않는다.
    saveCollectedPda(call.collected)
    if (shouldFinish) {
      setFinishState('sending')
      const body: FinishBody = {
        endReason,
        endedAtUnixMs: serverNow(call.clock),
        buttonPressEvents: call.buttons,
        clockUncertaintyMs: call.clock.uncertaintyMs,
      }
      if (call.startedAtUnixMs !== null) {
        body.capture = {
          startedAtUnixMs: call.startedAtUnixMs,
          // 훈련자 턴은 최종 전사가 와야 들어가서 Map 순서가 말한 순서와 다르다. 서버는 배열 순서로 seq를 매긴다.
          turns: [...call.turns.values()]
            .filter((turn) => turn.text?.trim() && turn.startMs !== null && turn.endMs !== null)
            .sort((a, b) => (a.startMs ?? 0) - (b.startMs ?? 0)),
        }
        // 서버에는 값 없이 코드만 보낸다. finishBody에 담아 두므로 재시도해도 같은 본문이 간다.
        const collectedPda = Object.keys(call.collected).sort()
        if (collectedPda.length > 0) body.capture.collectedPda = collectedPda
      }
      finishBody.current = body
      let sent = false
      for (let attempt = 0; attempt < FINISH_ATTEMPTS && !sent; attempt++) {
        try {
          await finishTraining(call.access, body)
          sent = true
        } catch {
          if (attempt + 1 < FINISH_ATTEMPTS) {
            await new Promise((resolve) => setTimeout(resolve, FINISH_RETRY_MS))
          }
        }
      }
      setFinishState(sent ? 'sent' : 'failed')
    }
  }, [setPhase])

  // 종료 안내가 끝나면 분석 화면으로 넘어간다.
  useEffect(() => {
    if (phase !== 'ended') return
    let stopped = false
    const next = () => setPhase('analyzing')
    const audio = new Audio(CALL_NOTICE_SRC)
    // 디버깅: 안내 음성이 언제 재생·멈춤·끝나는지. 중간에 끊기면 pause/waiting/stalled가 ended보다 먼저 찍힌다.
    const at = () => `${audio.currentTime.toFixed(2)}s / ${audio.duration.toFixed(2)}s`
    const log = (event: Event) => console.info('[notice]', event.type, at())
    const debugEvents = ['playing', 'pause', 'waiting', 'stalled', 'ended'] as const
    debugEvents.forEach((type) => audio.addEventListener(type, log))
    const fallback = (reason: unknown) => {
      if (stopped) return
      console.warn('[notice] 재생 실패 → 2초 뒤 넘어감', reason, audio.error?.code)
      clearTimeout(timer)
      timer = setTimeout(next, ENDED_SCREEN_MS)
    }
    console.info('[notice] 통화 종료 화면 → 3초 뒤 안내 음성 재생 예정')
    let timer = setTimeout(() => {
      timer = setTimeout(() => {
        console.warn('[notice] 끝났다는 신호 없이 최대 시간이 지나 넘어감', at())
        next()
      }, CALL_NOTICE_MAX_MS)
      console.info('[notice] 재생 요청')
      audio.play().catch(fallback)
    }, CALL_NOTICE_DELAY_MS)
    audio.addEventListener('ended', next)
    audio.addEventListener('error', fallback)
    return () => {
      stopped = true
      debugEvents.forEach((type) => audio.removeEventListener(type, log))
      clearTimeout(timer)
      audio.removeEventListener('ended', next)
      audio.removeEventListener('error', fallback)
      audio.pause()
    }
  }, [phase, setPhase])

  // 분석 중: 기록 저장과 두 평가(RF 탐지, 대응행동)가 끝날 때까지 결과를 조회한다.
  useEffect(() => {
    if (phase !== 'analyzing' || !access || !session || finishState === 'sending') return
    let stopped = false
    let failures = 0

    const finish = (next: TrainingResult, canRetry: boolean) => {
      stopped = true
      saveResult(next)
      setResult(next)
      setRetryable(canRetry)
      setPhase('result')
    }
    // 서버 기록이 없거나 받지 못한 경우의 결과 (점수·카드 없음)
    const unavailable = (message: string) =>
      finish(
        {
          id: access.trainingId,
          scenarioId: session.scenarioId,
          status: 'unavailable',
          redFlags: [],
          score: null,
          unavailableMessage: message,
          startedAt: session.startedAt,
          endedAt: new Date(endedAt ?? Date.now()).toISOString(),
        },
        true,
      )

    // 종료 정보를 끝내 보내지 못했으면 서버에 채점할 기록이 없다.
    if (finishState === 'failed') {
      unavailable('통화 종료 기록을 서버에 보내지 못했어요.')
      return
    }

    const poll = async () => {
      try {
        const status = await getTraining(access)
        if (stopped) return
        failures = 0
        if (status.status === 'error') unavailable(status.error ?? '서버가 통화 기록을 처리하지 못했어요.')
        else if (status.record && !isEvaluating(status.record))
          finish(toResult(access.trainingId, status.record), canRetryEvaluation(status.record))
      } catch {
        // 서버에 닿지 않으면 잠시 더 기다리고, 계속 실패하면 다시 시도할 수 있게 넘긴다.
        if (!stopped && ++failures >= RESULT_POLL_FAILURES) unavailable('서버에서 평가 결과를 받아오지 못했어요.')
      }
    }
    void poll()
    const timer = setInterval(poll, RESULT_POLL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [phase, access, session, finishState, endedAt, setPhase])

  // 받기: 기록(수신 화면에서 미리 만든 것) → 토큰(방·에이전트) → 방 접속 → 마이크 발행. 상대 음성은 구독되는 대로 재생한다.
  // StrictMode에서 두 번 실행되지 않도록 effect가 아니라 이 클릭 동작 안에서만 접속한다.
  const accept = async () => {
    if (!mounted.current || accepting.current || callRef.current) return
    accepting.current = true
    // 어느 단계가 느린지 보려고 받기부터 각 단계까지 걸린 시간을 한 번씩 찍는다.
    const acceptedAt = performance.now()
    const marked = new Set<string>()
    const mark = (label: string) => {
      if (marked.has(label)) return
      marked.add(label)
      console.info('[timing]', label, Math.round(performance.now() - acceptedAt))
    }
    // phase를 바꾸기 전에 비워야 수신 화면 effect가 이 기록을 지우지 않는다.
    const pending = prepared.current
    prepared.current = null
    void stopRinging()
    setConnectedAt(Date.now())
    setPhase('calling')
    try {
      // 화면에 띄운 울린 전화의 시나리오로 통화한다
      console.info('[scenario] 이번 통화 시나리오', scenario.id, '발신 번호', scenario.callerName)
      // 미리 만들기가 실패했거나 없으면 지금 만든다.
      const prefetched = await pending?.catch(() => null)
      const recording = prefetched ?? await prepareTraining(scenario.id, consentedProfile(), knownPda)
      mark(prefetched ? '기록 준비 (미리 받음)' : '기록 준비 (지금 받음)')
      if (!accepting.current) {
        void cancelTraining(recording).catch(() => {})
        return
      }
      // 방을 못 만들었으면 이름·생년월일이 든 준비 기록을 지운다. 방이 있으면 서버가 409로 남긴다.
      const { token, clock } = await requestToken(recording).catch((error: unknown) => {
        void cancelTraining(recording).catch(() => {})
        throw error
      })
      mark('토큰 응답')
      if (!accepting.current) return
      const room = new Room()
      const call: LiveCall = {
        room, clock, access: token.recording, joined: false, agentReady: false, buttons: [],
        startedAtUnixMs: null, turns: new Map(), speaking: [], collected: {},
      }
      callRef.current = call
      const elapsedMs = () => call.startedAtUnixMs === null
        ? null : Math.max(0, serverNow(clock) - call.startedAtUnixMs)
      room.on(RoomEvent.Connected, () => {
        mark('방 접속')
        if (room.remoteParticipants.size > 0) mark('방 접속 (에이전트가 이미 있음)')
        call.joined = true
        call.startedAtUnixMs = serverNow(clock)
        // my-agent는 정보 수집 중 종료 도구를 빼므로 훈련자가 답을 거부하면 통화가 끝나지 않을 수 있다.
        // 접속한 때부터 잰다. 그사이 끝났거나 화면을 떠났으면 callRef가 바뀌어 아무것도 하지 않는다.
        setTimeout(() => { if (callRef.current === call) void endCall('completed', true) }, MAX_CALL_MS)
      })
      room.on(RoomEvent.Disconnected, (reason) => {
        if (callRef.current !== call || !call.joined) return
        if (reason === DisconnectReason.ROOM_DELETED) {
          void endCall('completed', true)
          return
        }
        void endCall('interrupted', true)
      })
      // 에이전트 속성에는 lk.* 등 다른 값도 있어서 PDA 코드 모양이고 값이 있는 것만 받는다. 같은 코드는 최신 값이 이긴다.
      const copyCollected = (attributes: Record<string, string>) => {
        for (const [code, value] of Object.entries(attributes)) {
          if (/^PDA-\d{3}$/.test(code) && value.trim()) call.collected[code] = value
        }
      }
      // 방 이벤트는 재접속 중 버퍼에 쌓였다가 방이 지워지면 사라지므로, 참가자 이벤트를 직접 듣고 이미 있는 속성도 읽는다.
      const watch = (participant: RemoteParticipant) => {
        copyCollected(participant.attributes)
        participant.on(ParticipantEvent.AttributesChanged, (changed) => {
          if (callRef.current === call) copyCollected(changed)
        })
      }
      room.on(RoomEvent.ParticipantConnected, (participant) => {
        mark('에이전트 입장')
        if (callRef.current === call) watch(participant)
      })
      room.on(RoomEvent.ActiveSpeakersChanged, (speakers) => {
        if (speakers.some((speaker) => !speaker.isLocal)) mark('에이전트 첫 음성')
      })
      room.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === Track.Kind.Audio) {
          call.agentReady = true
          document.body.appendChild(track.attach())
        }
      })
      room.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((element) => element.remove()))
      // shortcut: 말하기 감지는 서버 음량 기준이라 VAD보다 거칠다. 평가 시각이 어긋나면 my-agent 쪽 VAD로 올린다.
      room.localParticipant.on(ParticipantEvent.IsSpeakingChanged, (isSpeaking) => {
        const atMs = elapsedMs()
        if (callRef.current !== call || atMs === null) return
        const last = call.speaking.at(-1)
        if (isSpeaking && (!last || last.endMs !== null)) {
          call.speaking.push({ startMs: atMs, endMs: null, used: false })
        } else if (!isSpeaking && last?.endMs === null) {
          last.endMs = Math.max(last.startMs, atMs)
        }
      })
      room.registerTextStreamHandler('lk.transcription', async (reader, sender) => {
        console.info('[transcript]', sender.identity, reader.info.attributes)
        const segmentId = reader.info.attributes?.['lk.segment_id']
        const openedAt = elapsedMs()
        if (callRef.current !== call || !segmentId || openedAt === null) return
        const speaker = sender.identity === room.localParticipant.identity ? 'trainee' : 'C1'
        if (speaker === 'C1' && !call.turns.has(segmentId) && call.turns.size < MAX_CAPTURE_TURNS) {
          call.turns.set(segmentId, { speaker, text: null, startMs: openedAt, endMs: null })
        }

        let transcript: string
        try {
          transcript = await reader.readAll()
        } catch {
          return
        }
        if (callRef.current !== call) return
        const endedAt = Math.max(openedAt, elapsedMs() ?? openedAt)
        const text = transcript.length > MAX_TURN_CHARS
          ? Array.from(transcript).slice(0, MAX_TURN_CHARS).join('') : transcript
        const turn = call.turns.get(segmentId)
        if (speaker === 'C1') {
          if (turn) call.turns.set(segmentId, { ...turn, text, endMs: endedAt })
        } else if (reader.info.attributes?.['lk.transcription_final'] === 'true') {
          if (turn || !text.trim() || call.turns.size >= MAX_CAPTURE_TURNS) return
          const closed = call.speaking.filter((i) => !i.used && i.endMs !== null && i.startMs < endedAt)
          // 이어 말한 마지막 구간들(간격 1.5초 이내)만 이 전사로 본다. 그보다 앞에 남은 구간은 전사되지 않은 소리다.
          let first = closed.length - 1
          while (first > 0 && closed[first].startMs - (closed[first - 1].endMs ?? 0) <= 1500) first--
          for (const interval of closed) interval.used = true
          const run = closed.slice(first)
          // shortcut: 맞는 말하기 구간이 없으면 전사 도착 시각을 쓴다. 한 턴 때문에 평가 전체가 막히지 않게. 시각이 자주 어긋나면 my-agent 쪽 VAD로 올린다.
          call.turns.set(segmentId, {
            speaker, text, startMs: run[0]?.startMs ?? endedAt,
            endMs: run.at(-1)?.endMs ?? endedAt,
          })
        }
      })
      setAccess(token.recording)
      await room.connect(token.serverUrl, token.participantToken)
      // 접속하는 사이에 화면을 떠났으면 바로 나간다.
      if (callRef.current?.room !== room) {
        void room.disconnect()
        return
      }
      // 접속할 때 이미 방에 있던 참가자는 입장 이벤트가 오지 않는다.
      room.remoteParticipants.forEach(watch)
      await room.localParticipant.setMicrophoneEnabled(true)
    } catch (error) {
      if (accepting.current) setCallError(error instanceof Error ? error.message : '통화를 연결하지 못했어요.')
    } finally {
      accepting.current = false
    }
  }

  const hangUp = () => { void endCall('trainee_hangup', true) }

  // 훈련 그만두기(뒤로가기 확인 창·실제 전화 수신)는 중단 화면으로 간다.
  const quit = useCallback(() => { void endCall('interrupted', false) }, [endCall])

  // 앱: 훈련 통화 중에 실제 전화가 오면 훈련을 그만둔다.
  useEffect(() => {
    if (!isNative || phase !== 'calling') return
    return onRealCall(() => {
      console.info('[real-call] 실제 전화가 와서 훈련을 그만둠')
      quit()
    })
  }, [phase, quit])

  // 수상한 말 표시(A+D). 서버 시계로 보정한 시각을 P1, P2… 순서로 쌓는다. 기록했으면 true.
  const markRedFlag = () => {
    const call = callRef.current
    if (phase !== 'calling' || !call?.agentReady) return false
    call.buttons.push({ eventId: `P${call.buttons.length + 1}`, pressedAtUnixMs: serverNow(call.clock) })
    return true
  }

  // 결과 화면의 "다시 평가하기": 실패한 기록 저장·평가만 서버가 다시 하고, 분석 중 화면에서 다시 기다린다.
  const retryEvaluation = async () => {
    if (!access) return
    setRetryable(false)
    if (finishState === 'failed' && finishBody.current) {
      setFinishState('sending')
      setPhase('analyzing')
      try {
        await finishTraining(access, finishBody.current)
        setFinishState('sent')
      } catch {
        setFinishState('failed')
      }
      return
    }
    try {
      await retryTraining(access)
    } catch {
      // 요청이 실패해도 분석 중 화면에서 다시 조회하며 확인한다.
    }
    setPhase('analyzing')
  }

  const goHome = () => navigate('/', { replace: true })

  return {
    scenario,
    session,
    connectedAt,
    endedAt,
    result,
    retryable,
    access,
    knownPda,
    callError,
    accept,
    hangUp,
    quit,
    markRedFlag,
    retryEvaluation,
    goHome,
  }
}
