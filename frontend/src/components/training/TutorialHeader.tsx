import BackButton from '../ui/BackButton.tsx'
import ProgressBar from '../ui/ProgressBar.tsx'
import styles from './TutorialHeader.module.scss'

type TutorialHeaderProps = {
  progress: number
  onBack: () => void
}

// progress는 0~12 (튜토리얼 진행 12칸 기준)
function TutorialHeader({ progress, onBack }: TutorialHeaderProps) {
  return (
    <div className={styles.header}>
      <BackButton onClick={onBack} />
      <div className={styles.progress}>
        <ProgressBar current={progress} total={12} />
      </div>
    </div>
  )
}

export default TutorialHeader
