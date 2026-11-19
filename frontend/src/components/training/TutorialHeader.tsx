import BackButton from '../ui/BackButton.tsx'
import ProgressBar from '../ui/ProgressBar.tsx'
import styles from './TutorialHeader.module.scss'

type TutorialHeaderProps = {
  progress: number
  // 이 사용자가 보게 될 전체 화면 수
  total: number
  onBack: () => void
}

function TutorialHeader({ progress, total, onBack }: TutorialHeaderProps) {
  return (
    <div className={styles.header}>
      <BackButton onClick={onBack} />
      <div className={styles.progress}>
        <ProgressBar current={progress} total={total} />
      </div>
    </div>
  )
}

export default TutorialHeader
