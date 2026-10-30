import CallBackground from './CallBackground.tsx'
import CallerInfo from './CallerInfo.tsx'
import screen from './CallScreen.module.scss'
import styles from './IncomingCall.module.scss'

type IncomingCallProps = {
  status?: string
  callerName: string
  callerNumber: string
  onAccept: () => void
  onDecline: () => void
}

function IncomingCall({ status = 'Incoming call', callerName, callerNumber, onAccept, onDecline }: IncomingCallProps) {
  return (
    <div className={screen.screen} data-home-bar="hidden">
      <CallBackground />
      <div className={screen.content}>
        <CallerInfo status={status} name={callerName} number={callerNumber} />

        <div className={styles.bottom}>
          <div className={styles.assist}>
            <img src="/assets/icons/call-assist.svg" alt="" />
            Call assist
          </div>
          <div className={styles.buttons}>
            <button type="button" className={`${styles.callButton} ${styles.accept}`} onClick={onAccept} aria-label="받기">
              <img src="/assets/icons/call-accept.svg" alt="" />
            </button>
            <button type="button" className={`${styles.callButton} ${styles.decline}`} onClick={onDecline} aria-label="거절">
              <img src="/assets/icons/call-decline.svg" alt="" />
            </button>
          </div>
          <div className={styles.handle} />
          <p className={styles.message}>Send message</p>
        </div>
      </div>
    </div>
  )
}

export default IncomingCall
