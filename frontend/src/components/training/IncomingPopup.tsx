import styles from './IncomingPopup.module.scss'

type IncomingPopupProps = {
  callerName: string
  callerNumber: string
  onAccept: () => void
  onDecline: () => void
}

// Send message는 시안 재현용 장식이다.
function IncomingPopup({ callerName, callerNumber, onAccept, onDecline }: IncomingPopupProps) {
  return (
    <div className={styles.popup} role="dialog" aria-label="전화 수신">
      <div className={styles.caller}>
        <span className={styles.label}>Incoming call</span>
        <span className={styles.name}>{callerName}</span>
        <span className={styles.number}>Mobile {callerNumber}</span>
      </div>
      <div className={styles.actions}>
        <button type="button" className={`${styles.button} ${styles.accept}`} onClick={onAccept} aria-label="받기">
          <img src="/assets/icons/call-accept.svg" alt="" />
        </button>
        <div className={styles.message}>
          Send message
          <img src="/assets/icons/chevron-down.svg" alt="" />
        </div>
        <button type="button" className={`${styles.button} ${styles.decline}`} onClick={onDecline} aria-label="거절">
          <img src="/assets/icons/call-decline.svg" alt="" />
        </button>
      </div>
    </div>
  )
}

export default IncomingPopup
