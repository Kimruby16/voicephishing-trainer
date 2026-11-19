import { Navigate, useNavigate, useParams } from 'react-router'
import TrainingResultView from '../components/training/TrainingResultView.tsx'
import BackButton from '../components/ui/BackButton.tsx'
import Button from '../components/ui/Button.tsx'
import { isDevMode } from '../lib/devMode.ts'
import { loadResults } from '../lib/resultStorage.ts'
import { mockScenario } from '../mocks/scenario.ts'
import styles from './WrongNoteDetailPage.module.scss'

const formatDate = (iso: string) => {
  const date = new Date(iso)
  return `${date.getMonth() + 1}월 ${date.getDate()}일`
}

// 오답노트 항목을 누르면 그 회차의 결과 화면을 다시 보여준다.
function WrongNoteDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const results = loadResults()
  const resultIndex = results.findIndex((item) => item.id === id)
  const result = resultIndex >= 0 ? results[resultIndex] : undefined

  if (!result) return <Navigate to="/wrong-notes" replace />

  return (
    <>
      <div className={styles.back}>
        <BackButton onClick={() => navigate('/wrong-notes')} />
        <span className={styles.meta}>
          {results.length - resultIndex}회차 · {formatDate(result.endedAt)}
        </span>
      </div>
      <TrainingResultView scenario={mockScenario} result={result} />
      {isDevMode() && (
        <div className={styles.dev}>
          <Button variant="secondary" size="medium" onClick={() => navigate(`/wrong-notes/${result.id}/dev`)}>
            개발자 평가 보기
          </Button>
        </div>
      )}
    </>
  )
}

export default WrongNoteDetailPage
