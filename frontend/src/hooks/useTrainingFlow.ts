import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { Room, RoomEvent, Track } from 'livekit-client'
import { mockScenario } from '../mocks/scenario.ts'
import { saveResult } from '../lib/resultStorage.ts'
import { loadRingingScenario } from '../lib/callSchedule.ts'
import { canRetryEvaluation, isEvaluating, toResult } from '../lib/trainingResult.ts'
import { isNative, onRealCall, releaseLockScreen, stopRinging } from '../lib/native.ts'
import {
  finishTraining,
  getConnection,
  getTraining,
  requestToken,
  retryTraining,
  serverNow,
  type ButtonPress,
  type ConnectionStatus,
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
const CONNECTION_POLL_MS = 1000
const RESULT_POLL_MS = 2000
// 결과 조회가 연속으로 이만큼(약 30초) 실패하면 기다리지 않고 다시 시도할 수 있게 한다.
const RESULT_POLL_FAILURES = 15
const FINISH_ATTEMPTS = 3
const FINISH_RETRY_MS = 1000
// AI가 통화를 끝냈다는 신호의 topic (backend/agent.py CALL_END_TOPIC)
const CALL_END_TOPIC = 'call-end'

// scenario: 홈에서 시작할 때 서버에서 받아 온 시나리오. 없으면(알림으로 연 예약 전화) 예약할 때 받아 둔 시나리오.
export type TrainingStartState = { startTraining: true; scenario?: NextScenario }

// 실제 통화(LiveKit 방)와 기록에 필요한 값. 화면에 그리지 않으므로 ref에 둔다.
type LiveCall = {
  room: Room
  clock: ServerClock
  access: RecordingAccess
  joined: boolean
  // 에이전트가 기록을 시작했는지(연결 상태가 처음 connected가 됨). 그 전 버튼은 서버가 채점을 막아서 받지 않는다.
  agentReady: boolean
  buttons: ButtonPress[]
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
  const [connection, setConnection] = useState<ConnectionStatus | null>(null)
  const [callError, setCallError] = useState<string | null>(null)
  const callRef = useRef<LiveCall | null>(null)
  const accepting = useRef(false)
  const finishBody = useRef<FinishBody | null>(null)
  // AI가 끊었을 때 할 일. 방 이벤트는 받기 시점에 등록돼서 최신 access·phase를 쓰도록 매번 새 함수로 바꿔 둔다.
  const callerHangUpRef = useRef((_reason: EndReason) => {})

  // 시작 신호를 지워서 새로고침하면 세션이 다시 만들어지지 않게 한다.
  useEffect(() => {
    if (location.state) navigate('.', { replace: true, state: null })
  }, [location.state, navigate])

  // 앱: 훈련 화면을 벗어나면(거절·결과 확인·중단·뒤로가기 모두) 벨소리를 멈추고 잠금화면 위 표시를 해제한다.
  // 통화 중이었다면 방에서도 나간다.
  // (개발 서버의 StrictMode에서는 처음에 한 번 더 실행되지만, 그때는 아직 방이 없다)
  useEffect(
    () => () => {
      void stopRinging()
      void releaseLockScreen()
      accepting.current = false
      void callRef.current?.room.disconnect()
      callRef.current = null
    },
    [],
  )

  const phase = session?.phase

  const setPhase = (next: TrainingPhase) => setSession((prev) => (prev ? { ...prev, phase: next } : prev))

  // 통화 중: 에이전트·Gemini 연결 상태를 약 1초마다 확인한다.
  useEffect(() => {
    if (phase !== 'calling' || !access) return
    let stopped = false
    const poll = async () => {
      try {
        const status = await getConnection(access)
        if (stopped) return
        if (status.status === 'connected' && callRef.current) callRef.current.agentReady = true
        setConnection(status)
      } catch {
        // 한 번 실패는 넘기고 다음 조회에서 다시 확인한다.
      }
    }
    void poll()
    const timer = setInterval(poll, CONNECTION_POLL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [phase, access])

  // 통화 종료 화면에서 3초 뒤 "AI로 생성된 모의 전화" 안내 음성을 틀고, 끝나면 분석 중 화면으로 (그동안 서버가 평가한다).
  // 재생하지 못하면 2초 뒤에 넘어간다. 화면을 벗어나면 소리와 타이머를 멈춘다.
  useEffect(() => {
    if (phase !== 'ended') return
    const next = () => setPhase('analyzing')
    const audio = new Audio(CALL_NOTICE_SRC)
    // 디버깅: 안내 음성이 언제 재생·멈춤·끝나는지. 중간에 끊기면 pause/waiting/stalled가 ended보다 먼저 찍힌다.
    const at = () => `${audio.currentTime.toFixed(2)}s / ${audio.duration.toFixed(2)}s`
    const log = (event: Event) => console.info('[notice]', event.type, at())
    const debugEvents = ['playing', 'pause', 'waiting', 'stalled', 'ended'] as const
    debugEvents.forEach((type) => audio.addEventListener(type, log))
    const fallback = (reason: unknown) => {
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
      debugEvents.forEach((type) => audio.removeEventListener(type, log))
      clearTimeout(timer)
      audio.removeEventListener('ended', next)
      audio.pause()
    }
  }, [phase])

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
    const unavailable = (canRetry: boolean) =>
      finish(
        {
          id: access.trainingId,
          scenarioId: session.scenarioId,
          status: 'unavailable',
          redFlags: [],
          score: null,
          startedAt: session.startedAt,
          endedAt: new Date(endedAt ?? Date.now()).toISOString(),
        },
        canRetry,
      )

    // 종료 정보를 끝내 보내지 못했으면 서버에 채점할 기록이 없다.
    if (finishState === 'failed') {
      unavailable(true)
      return
    }

    const poll = async () => {
      try {
        const status = await getTraining(access)
        if (stopped) return
        failures = 0
        if (status.status === 'error') unavailable(true)
        else if (status.record && !isEvaluating(status.record))
          finish(toResult(access.trainingId, status.record), canRetryEvaluation(status.record))
      } catch {
        // 서버에 닿지 않으면 잠시 더 기다리고, 계속 실패하면 다시 시도할 수 있게 넘긴다.
        if (!stopped && ++failures >= RESULT_POLL_FAILURES) unavailable(true)
      }
    }
    void poll()
    const timer = setInterval(poll, RESULT_POLL_MS)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [phase, access, session, finishState, endedAt])

  // 받기: 토큰 → 방 접속 → 마이크 발행. 상대 음성은 구독되는 대로 재생한다.
  // StrictMode에서 두 번 실행되지 않도록 effect가 아니라 이 클릭 동작 안에서만 접속한다.
  const accept = async () => {
    if (accepting.current || callRef.current) return
    accepting.current = true
    void stopRinging()
    setConnectedAt(Date.now())
    setPhase('calling')
    try {
      // 화면에 띄운 울린 전화의 시나리오로 통화한다
      console.info('[scenario] 이번 통화 시나리오', scenario.id, '발신 번호', scenario.callerName)
      const { token, clock } = await requestToken(scenario.id)
      if (!accepting.current) return
      const room = new Room()
      const call: LiveCall = { room, clock, access: token.recording, joined: false, agentReady: false, buttons: [] }
      callRef.current = call
      room.on(RoomEvent.Connected, () => { call.joined = true })
      room.on(RoomEvent.Disconnected, () => {
        if (callRef.current === call && call.joined) callerHangUpRef.current('interrupted')
      })
      room.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === Track.Kind.Audio) document.body.appendChild(track.attach())
      })
      room.on(RoomEvent.TrackUnsubscribed, (track) => track.detach().forEach((element) => element.remove()))
      room.on(RoomEvent.DataReceived, (_payload, _participant, _kind, topic) => {
        console.info('[call-end] 방에서 데이터 받음 topic=', topic)
        if (topic === CALL_END_TOPIC && callRef.current === call) callerHangUpRef.current('completed')
      })
      setAccess(token.recording)
      await room.connect(token.serverUrl, token.participantToken)
      // 접속하는 사이에 화면을 떠났으면 바로 나간다.
      if (callRef.current?.room !== room) {
        void room.disconnect()
        return
      }
      await room.localParticipant.setMicrophoneEnabled(true)
    } catch (error) {
      if (accepting.current) setCallError(error instanceof Error ? error.message : '통화를 연결하지 못했어요.')
    } finally {
      accepting.current = false
    }
  }

  // 종료 정보를 서버에 저장한 뒤 방에서 나간다 (에이전트가 종료 파일을 보고 마지막 전사를 저장한다).
  const endCall = async (endReason: EndReason) => {
    const call = callRef.current
    accepting.current = false
    callRef.current = null
    setEndedAt(Date.now())
    if (!call) return
    let sent = false
    if (call.joined || call.agentReady || endReason === 'completed') {
      setFinishState('sending')
      // 재전송은 처음과 같은 본문이어야 해서 한 번만 만든다.
      const body: FinishBody = {
        endReason,
        endedAtUnixMs: serverNow(call.clock),
        buttonPressEvents: call.buttons,
        clockUncertaintyMs: call.clock.uncertaintyMs,
      }
      finishBody.current = body
      for (let attempt = 0; attempt < FINISH_ATTEMPTS && !sent; attempt++) {
        try {
          await finishTraining(call.access, body)
          sent = true
        } catch {
          await new Promise((resolve) => setTimeout(resolve, FINISH_RETRY_MS))
        }
      }
      setFinishState(sent ? 'sent' : 'failed')
    }
    void call.room.disconnect()
  }

  // 빨간 끊기: 의심해서 끊음. 채점 대상이라 결과로 간다. 연결 전이면 취소로 처리한다.
  const hangUp = () => {
    const call = callRef.current
    if (!call && !accepting.current) return
    setPhase(call?.joined || call?.agentReady ? 'ended' : 'paused')
    void endCall('trainee_hangup')
  }

  // AI가 끊음(대화 마무리·최대 통화 시간): 사용자가 끊을 때와 같이 종료 정보를 보내고 결과로 간다.
  useEffect(() => {
    callerHangUpRef.current = (reason) => {
      console.info('[call-end] AI 종료 신호 처리: phase=', phase, 'agentReady=', callRef.current?.agentReady)
      if (phase !== 'calling' || !callRef.current) return
      setPhase('ended')
      void endCall(reason)
    }
  })

  // 훈련 그만두기(뒤로가기 확인 창·재연결 실패 창·실제 전화 수신): 결과 없이 멈춤 화면으로.
  const quit = () => {
    void endCall('interrupted')
    setPhase('paused')
  }

  // 앱: 훈련 통화 중에 실제 전화가 오면 훈련을 그만둔다.
  useEffect(() => {
    if (!isNative || phase !== 'calling') return
    return onRealCall(() => {
      console.info('[real-call] 실제 전화가 와서 훈련을 그만둠')
      quit()
    })
  }, [phase])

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
    connection,
    callError,
    accept,
    hangUp,
    quit,
    markRedFlag,
    retryEvaluation,
    goHome,
  }
}
