import styles from './ProgressBar.module.scss'

type ProgressBarProps = {
  current: number
  total: number
}

function ProgressBar({ current, total }: ProgressBarProps) {
  const percent = Math.min(100, (current / total) * 100)

  return (
    <div className={styles.track} role="progressbar" aria-valuenow={current} aria-valuemin={0} aria-valuemax={total}>
      <div className={styles.fill} style={{ width: `${percent}%` }} />
    </div>
  )
}

export default ProgressBar
