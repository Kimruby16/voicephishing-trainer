import { useEffect, useState } from 'react'
import { Navigate, useBlocker } from 'react-router'
import { useTrainingFlow } from '../hooks/useTrainingFlow.ts'
import { useCallTimer } from '../hooks/useCallTimer.ts'
import { useRedFlagKeys } from '../hooks/useRedFlagKeys.ts'
import IncomingCall from '../components/training/IncomingCall.tsx'
import InCall from '../components/training/InCall.tsx'
import CallEnded from '../components/training/CallEnded.tsx'
import TrainingResultView from '../components/training/TrainingResultView.tsx'
import TrainingPaused from '../components/training/TrainingPaused.tsx'
import TrainingAnalyzing from '../components/training/TrainingAnalyzing.tsx'
import Modal from '../components/ui/Modal.tsx'
import Button from '../components/ui/Button.tsx'
import { isNative, stopRinging } from '../lib/native.ts'
import { hasMicrophone, openAppSettings, requestMicrophone } from '../lib/permissions.ts'
import styles from './TrainingPage.module.scss'

// 마이크 확인 창: ask = 팝업으로 요청, settings = 거부돼서 앱 설정에서 켜야 함
type MicAsk = 'ask' | 'settings'

function TrainingPage() {
  const {
    scenario,
    session,
    connectedAt,
    endedAt,
    result,
    retryable,
    callError,
    accept,
    hangUp,
    quit,
    markRedFlag,
    retryEvaluation,
    goHome,
  } = useTrainingFlow()
  const [redFlagCount, setRedFlagCount] = useState(0)
  const [micAsk, setMicAsk] = useState<MicAsk | null>(null)
  // LiveKit 재연결을 3번 실패하면 띄운다. (LiveKit 연결 시 true로 바꾸는 부분을 붙인다)
  const [reconnectOpen, setReconnectOpen] = useState(false)

  const phase = session?.phase
  const calling = phase === 'calling'
  const seconds = useCallTimer(calling ? connectedAt : null)

  // 통화 중에 브라우저 뒤로가기를 누르면 이동을 막고 중단 확인 창을 띄운다.
  const blocker = useBlocker(calling && !callError)

  // 기록된 입력만 안내 문구를 띄운다 (통화가 연결되기 전 입력은 버린다).
  useRedFlagKeys(calling, () => {
    if (markRedFlag()) setRedFlagCount((count) => count + 1)
  })

  // 앱 설정에서 마이크를 켜고 돌아오면 바로 통화를 시작한다.
  useEffect(() => {
    if (micAsk !== 'settings') return
    const handleVisibility = async () => {
      if (document.visibilityState !== 'visible' || !(await hasMicrophone())) return
      setMicAsk(null)
      accept()
    }
    document.addEventListener('visibilitychange', handleVisibility)
    return () => document.removeEventListener('visibilitychange', handleVisibility)
  }, [micAsk, accept])

  if (!session) return <Navigate to="/" replace />

  // 받기: 마이크 없이는 훈련이 안 되므로 먼저 확인한다. 확인 창이 떠 있는 동안 벨소리는 멈춘다.
  const acceptCall = async () => {
    if (await hasMicrophone()) {
      accept()
      return
    }
    void stopRinging()
    setMicAsk('ask')
  }

  const allowMicrophone = async () => {
    if (await requestMicrophone()) {
      setMicAsk(null)
      accept()
    } else if (isNative) {
      setMicAsk('settings')
    }
  }

  const closeQuit = () => {
    if (blocker.state === 'blocked') blocker.reset()
  }

  const confirmQuit = () => {
    closeQuit()
    quit()
  }

  const endedSeconds = connectedAt !== null && endedAt !== null ? Math.floor((endedAt - connectedAt) / 1000) : 0

  return (
    <>
      {phase === 'incoming' && (
        <IncomingCall
          callerName={scenario.callerName}
          callerNumber={scenario.callerNumber}
          onAccept={acceptCall}
          onDecline={goHome}
        />
      )}
      {phase === 'calling' && (
        <InCall
          callerName={scenario.callerName}
          callerNumber={scenario.callerNumber}
          seconds={seconds}
          redFlagCount={redFlagCount}
          onEnd={hangUp}
        />
      )}
      {phase === 'ended' && (
        <CallEnded callerName={scenario.callerName} callerNumber={scenario.callerNumber} seconds={endedSeconds} />
      )}
      {phase === 'analyzing' && <TrainingAnalyzing />}
      {phase === 'result' && result && (
        <TrainingResultView result={result} onNext={goHome} onRetry={retryable ? retryEvaluation : undefined} />
      )}
      {phase === 'paused' && <TrainingPaused onConfirm={goHome} />}

      {/* 통화 중 뒤로가기: 그만둘지 묻는다. 빨간 끊기 버튼은 묻지 않고 바로 끊는다(의심해서 끊음). */}
      {calling && blocker.state === 'blocked' && (
        <Modal
          title={
            <>
              지금 훈련을 <em>끝낼까요?</em>
            </>
          }
          description="끝내도 언제든 다시 훈련할 수 있어요"
          actions={
            <>
              <Button variant="secondary" size="medium" className={styles.permissionButton} onClick={confirmQuit}>
                훈련 종료
              </Button>
              <Button size="medium" className={`${styles.permissionButton} ${styles.permissionButtonPrimary}`} onClick={closeQuit}>
                계속하기
              </Button>
            </>
          }
        />
      )}

      {calling && callError && (
        <Modal
          title={
            <>
              통화를 <em>연결하지 못했어요</em>
            </>
          }
          description={callError}
          actions={
            <Button size="medium" className={styles.permissionButtonPrimary} onClick={goHome}>
              홈으로
            </Button>
          }
        />
      )}

      {calling && reconnectOpen && (
        <Modal
          title={
            <>
              현재 연결이 <em>원활하지 않습니다</em>
            </>
          }
          description="끝내도 언제든 다시 할 수 있어요"
          actions={
            <>
              <Button
                variant="secondary"
                size="medium"
                onClick={() => {
                  setReconnectOpen(false)
                  quit()
                }}
              >
                훈련 중단
              </Button>
              {/* 재연결: LiveKit 연결 시 다시 연결하는 동작을 붙인다 */}
              <Button size="medium" onClick={() => setReconnectOpen(false)}>
                재연결
              </Button>
            </>
          }
        />
      )}

      {phase === 'incoming' && micAsk && (
        <Modal
          title={
            <>
              <em>마이크</em>가 필요해요
            </>
          }
          description={
            micAsk === 'ask'
              ? '마이크를 허용해야 훈련할 수 있어요'
              : '설정의 권한에서 마이크를 허용해주세요'
          }
          actions={
            <>
              <Button variant="secondary" size="medium" className={styles.permissionButton} onClick={goHome}>
                훈련 종료
              </Button>
              {micAsk === 'ask' ? (
                <Button size="medium" className={`${styles.permissionButton} ${styles.permissionButtonPrimary}`} onClick={allowMicrophone}>
                  허용하기
                </Button>
              ) : (
                <Button size="medium" className={`${styles.permissionButton} ${styles.permissionButtonPrimary}`} onClick={() => void openAppSettings()}>
                  설정으로 이동
                </Button>
              )}
            </>
          }
        />
      )}
    </>
  )
}

export default TrainingPage
