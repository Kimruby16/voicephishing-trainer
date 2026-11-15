import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { mockScenario } from '../mocks/scenario.ts'
import { releaseLockScreen, stopRinging } from '../lib/native.ts'
import { useLiveKitCall } from './useLiveKitCall.ts'
import type { TrainingPhase, TrainingSession } from '../types/training.ts'

const RESULT_DELAY_MS = 2000

export type TrainingStartState = { startTraining: true }

// 홈에서 navigate('/training', { state: { startTraining: true } })로 들어올 때만 세션을 만든다.
// 새로고침이나 주소 직접 입력이면 세션이 없어서 페이지가 홈으로 보낸다.
export function useTrainingFlow() {
  const location = useLocation()
  const navigate = useNavigate()
  const scenario = mockScenario

  const [session, setSession] = useState<TrainingSession | null>(() =>
    (location.state as TrainingStartState | null)?.startTraining
      ? { scenarioId: scenario.id, phase: 'incoming', startedAt: new Date().toISOString(), foundRedFlags: [] }
      : null,
  )
  const [connectedAt, setConnectedAt] = useState<number | null>(null)
  const [endedAt, setEndedAt] = useState<number | null>(null)
  const attempt = useRef(0)
  const accepting = useRef(false)

  // 시작 신호를 지워서 새로고침하면 세션이 다시 만들어지지 않게 한다.
  useEffect(() => {
    if (location.state) navigate('.', { replace: true, state: null })
  }, [location.state, navigate])

  // 앱: 훈련 화면을 벗어나면(거절·결과 확인·중단·뒤로가기 모두) 벨소리를 멈추고 잠금화면 위 표시를 해제한다.
  // (개발 서버의 StrictMode에서는 처음에 한 번 더 실행되지만, 앱은 배포용 빌드라 화면을 떠날 때만 실행된다)
  useEffect(
    () => () => {
      void stopRinging()
      void releaseLockScreen()
    },
    [],
  )

  const phase = session?.phase

  const setPhase =(next: TrainingPhase) => setSession((prev) => (prev ? { ...prev, phase: next } : prev))
  const call = useLiveKitCall(() => {
    accepting.current = false
    setPhase('connection-error')
  })
  const { disconnect } = call

  // 통화 중: 시나리오 길이가 지나면 상대가 끊는다.
  useEffect(() => {
    if (phase !== 'calling' || connectedAt === null) return
    const remaining = connectedAt + scenario.durationSec * 1000 - Date.now()
    const timer = setTimeout(() => {
      // A duration limit is an interruption, not evidence of scenario completion.
      disconnect('interrupted')
      setEndedAt(Date.now())
      setPhase('ended')
    }, remaining)
    return () => clearTimeout(timer)
  }, [phase, connectedAt, scenario.durationSec, disconnect])

  // 실제 통화는 평가하지 않는다. 종료 후 전사·JSON 저장 상태를 보여준다.
  useEffect(() => {
    if (phase !== 'ended' || !session) return
    const timer = setTimeout(() => {
      setPhase('result')
    }, RESULT_DELAY_MS)
    return () => clearTimeout(timer)
  }, [phase, session])

  // 앱: 벨소리를 멈추고, 잠금화면 위에 떠 있었다면 통화가 끝날 때까지 그대로 둔다.
  const accept = async () => {
    if (accepting.current || (phase !== 'incoming' && phase !== 'connection-error')) return
    accepting.current = true
    const currentAttempt = ++attempt.current
    void stopRinging()
    setConnectedAt(null)
    setEndedAt(null)
    setSession((prev) => prev ? { ...prev, phase: 'connecting', foundRedFlags: [] } : prev)
    const connected = await call.connect(scenario.id)
    if (attempt.current !== currentAttempt) return
    accepting.current = false
    if (connected) {
      setConnectedAt(Date.now())
      setPhase('calling')
    } else {
      // A cancelled attempt may finish after the user has already left this phase.
      setSession((prev) => prev?.phase === 'connecting' ? { ...prev, phase: 'connection-error' } : prev)
    }
  }

  const quit = () => {
    attempt.current++
    accepting.current = false
    call.disconnect('trainee_hangup')
    setEndedAt(Date.now())
    setPhase('paused')
  }

  // 판정 없이 원본 입력만 보존한다. RF 표와의 매칭은 추후 평가 단계에서 한다.
  const markRedFlag = (pressedAtDeviceUnixMs?: number) => {
    if (phase !== 'calling' || connectedAt === null) return
    call.markSuspicion(pressedAtDeviceUnixMs)
  }

  const goHome = () => {
    attempt.current++
    accepting.current = false
    call.disconnect()
    navigate('/', { replace: true })
  }

  return { scenario, session, connectedAt, endedAt, accept, quit, markRedFlag, goHome, call }
}
