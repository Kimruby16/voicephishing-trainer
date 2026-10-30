import { useNavigate } from 'react-router'
import Button from '../components/ui/Button.tsx'
import type { TrainingStartState } from '../hooks/useTrainingFlow.ts'
import styles from './HomePage.module.scss'

// 3단계에서 홈 화면 전체를 구현한다. 지금은 훈련 시작 버튼만 둔다.
function HomePage() {
  const navigate = useNavigate()
  const startState: TrainingStartState = { startTraining: true }

  return (
    <div className={styles.home}>
      <Button className={styles.cta} icon="/assets/icons/phone.svg" onClick={() => navigate('/training', { state: startState })}>
        보이스피싱 훈련하기
      </Button>
    </div>
  )
}

export default HomePage
