import { useEffect } from 'react'
import { Outlet, useNavigate } from 'react-router'
import PhoneFrame from '../components/ui/PhoneFrame.tsx'
import IncomingPopup from '../components/training/IncomingPopup.tsx'
import { useRandomCall } from '../hooks/useRandomCall.ts'
import type { TrainingStartState } from '../hooks/useTrainingFlow.ts'
import { isNative, onIncomingCall } from '../lib/native.ts'
import { mockScenario } from '../mocks/scenario.ts'

function RootLayout() {
  const navigate = useNavigate()
  const { pending, dismiss } = useRandomCall()

  const accept = () => {
    dismiss()
    const startState: TrainingStartState = { startTraining: true }
    navigate('/training', { state: startState })
  }

  // 앱: 전화가 오면 앱이 꺼져 있었든, 뒤에 있었든, 보고 있었든 바로 수신 화면(C1)으로 간다.
  useEffect(() => {
    if (!isNative) return
    return onIncomingCall(() => {
      const startState: TrainingStartState = { startTraining: true }
      navigate('/training', { state: startState })
    })
  }, [navigate])

  return (
    <PhoneFrame>
      <Outlet />
      {pending && (
        <IncomingPopup
          callerName={mockScenario.callerName}
          callerNumber={mockScenario.callerNumber}
          onAccept={accept}
          onDecline={dismiss}
        />
      )}
    </PhoneFrame>
  )
}

export default RootLayout
