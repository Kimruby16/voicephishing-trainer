import styles from './BackButton.module.scss'

type BackButtonProps = {
  onClick: () => void
}

function BackButton({ onClick }: BackButtonProps) {
  return (
    <button type="button" className={styles.backButton} onClick={onClick} aria-label="뒤로가기">
      <svg className={styles.icon} viewBox="0 0 28 24" fill="none">
        <path d="M26 12H7M14 5L7 12L14 19" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  )
}

export default BackButton
