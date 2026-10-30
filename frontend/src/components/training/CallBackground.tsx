import styles from './CallBackground.module.scss'

type CallBackgroundProps = {
  dimmed?: boolean
}

function CallBackground({ dimmed = false }: CallBackgroundProps) {
  return <div className={dimmed ? `${styles.background} ${styles.dim}` : styles.background} />
}

export default CallBackground
