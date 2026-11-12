import Button from '../ui/Button.tsx'
import styles from './TrainingPaused.module.scss'

type TrainingPausedProps = {
  onConfirm: () => void
}

function TrainingPaused({ onConfirm }: TrainingPausedProps) {
  return (
    <div className={styles.paused}>
      <h1 className={styles.title}>
        훈련을 <em>중간에 멈췄어요</em>
      </h1>
      <p className={styles.sub}>언제든지 다시 훈련할 수 있어요</p>
      <div className={styles.icon}>
        <span />
        <span />
      </div>
      <div className={styles.cta}>
        <Button onClick={onConfirm}>확인</Button>
      </div>
    </div>
  )
}

export default TrainingPaused
