import { Navigate, useNavigate, useParams } from 'react-router'
import TrainingResultView from '../components/training/TrainingResultView.tsx'
import { loadResults } from '../lib/resultStorage.ts'
import { mockScenario } from '../mocks/scenario.ts'

// 오답노트 항목을 누르면 그 회차의 결과 화면을 다시 보여준다.
function WrongNoteDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const result = loadResults().find((item) => item.id === id)

  if (!result) return <Navigate to="/wrong-notes" replace />

  return <TrainingResultView scenario={mockScenario} result={result} nextLabel="확인" onNext={() => navigate('/wrong-notes')} />
}

export default WrongNoteDetailPage
