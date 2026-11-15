import { useState } from 'react'
import { Navigate, useBlocker } from 'react-router'
import { useTrainingFlow } from '../hooks/useTrainingFlow.ts'
import { useCallTimer } from '../hooks/useCallTimer.ts'
import { useRedFlagKeys } from '../hooks/useRedFlagKeys.ts'
import IncomingCall from '../components/training/IncomingCall.tsx'
import InCall from '../components/training/InCall.tsx'
import CallEnded from '../components/training/CallEnded.tsx'
import TrainingResultView from '../components/training/TrainingResultView.tsx'
import TrainingPaused from '../components/training/TrainingPaused.tsx'
import Modal from '../components/ui/Modal.tsx'
import Button from '../components/ui/Button.tsx'

function TrainingPage() {
  const { scenario, session, connectedAt, endedAt, result, accept, quit, markRedFlag, goHome, call } = useTrainingFlow()
  const [quitOpen, setQuitOpen] = useState(false)
  const [redFlagCount, setRedFlagCount] = useState(0)

  const phase = session?.phase
  const calling = phase === 'calling'
  const inCall = calling || phase === 'connecting' || phase === 'connection-error'
  const seconds = useCallTimer(calling ? connectedAt : null)

  // 통화 중에 브라우저 뒤로가기를 누르면 이동을 막고 중단 확인 창을 띄운다.
  const blocker = useBlocker(calling || phase === 'connecting')

  useRedFlagKeys(calling, () => {
    markRedFlag()
    setRedFlagCount((count) => count + 1)
  })

  if (!session) return <Navigate to="/" replace />

  const closeQuit = () => {
    setQuitOpen(false)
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
          onAccept={accept}
          onDecline={goHome}
        />
      )}
      {inCall && (
        <InCall
          callerName={scenario.callerName}
          callerNumber={scenario.callerNumber}
          seconds={seconds}
          redFlagCount={redFlagCount}
          connectionLabel={phase === 'connecting' ? (call.status === 'waiting-agent' ? '훈련 상대 연결 중…' : '통화 연결 중…')
            : call.status === 'reconnecting' ? '다시 연결 중…' : phase === 'connection-error' ? '연결되지 않음' : undefined}
          muted={call.muted}
          muteDisabled={!calling || call.mutePending || call.status !== 'connected'}
          onToggleMute={() => void call.toggleMute()}
          needsAudio={call.needsAudio}
          onStartAudio={call.startAudio}
          onEnd={() => setQuitOpen(true)}
        />
      )}
      {phase === 'ended' && (
        <CallEnded callerName={scenario.callerName} callerNumber={scenario.callerNumber} seconds={endedSeconds} />
      )}
      {phase === 'result' && result && <TrainingResultView scenario={scenario} result={result} onNext={goHome} />}
      {phase === 'paused' && <TrainingPaused onConfirm={goHome} />}

      {phase === 'connection-error' && (
        <Modal title="통화를 연결하지 못했어요" description={call.error ?? '잠시 후 다시 시도해 주세요.'}
          actions={<>
            <Button variant="secondary" size="medium" onClick={goHome}>홈으로</Button>
            <Button size="medium" onClick={() => { setQuitOpen(false); setRedFlagCount(0); void accept() }}>다시 연결</Button>
          </>} />
      )}
      {(calling || phase === 'connecting') && (quitOpen || blocker.state === 'blocked') && (
        <Modal
          title={
            <>
              지금 훈련을 <em>끝낼까요?</em>
            </>
          }
          description="끝내도 언제든 다시 훈련할 수 있어요"
          actions={
            <>
              <Button variant="secondary" size="medium" onClick={confirmQuit}>
                그만할게요
              </Button>
              <Button size="medium" onClick={closeQuit}>
                계속할게요
              </Button>
            </>
          }
        />
      )}
    </>
  )
}

export default TrainingPage
