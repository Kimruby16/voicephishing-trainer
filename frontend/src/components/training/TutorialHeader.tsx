import BackButton from '../ui/BackButton.tsx'
import ProgressBar from '../ui/ProgressBar.tsx'
import styles from './TutorialHeader.module.scss'

type TutorialHeaderProps = {
  progress: number
  onBack?: () => void
}

// progress는 0~10 (튜토리얼 진행 10칸 기준)
function TutorialHeader({ progress, onBack }: TutorialHeaderProps) {
  return (
    <div className={styles.header}>
      {onBack ? <BackButton onClick={onBack} /> : <span className={styles.spacer} />}
      <div className={styles.progress}>
        <ProgressBar current={progress} total={10} />
      </div>
    </div>
  )
}

export default TutorialHeader
