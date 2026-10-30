import { Outlet, useNavigate } from 'react-router'
import PhoneFrame from '../components/ui/PhoneFrame.tsx'
import IncomingPopup from '../components/training/IncomingPopup.tsx'
import { useRandomCall } from '../hooks/useRandomCall.ts'
import type { TrainingStartState } from '../hooks/useTrainingFlow.ts'
import { mockScenario } from '../mocks/scenario.ts'

function RootLayout() {
  const navigate = useNavigate()
  const { pending, dismiss } = useRandomCall()

  const accept = () => {
    dismiss()
    const startState: TrainingStartState = { startTraining: true }
    navigate('/training', { state: startState })
  }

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
