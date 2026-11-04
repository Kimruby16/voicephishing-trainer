import { formatCallTime } from '../../hooks/useCallTimer.ts'
import CallerInfo from './CallerInfo.tsx'
import screen from './CallScreen.module.scss'
import styles from './CallEnded.module.scss'

type CallEndedProps = {
  callerName: string
  callerNumber: string
  seconds: number
}

// 통화 종료 화면. 버튼은 시안 재현용 장식이며 잠시 뒤 결과 화면으로 넘어간다.
function CallEnded({ callerName, callerNumber, seconds }: CallEndedProps) {
  return (
    <div className={screen.screen} data-home-bar="dim">
      <div className={screen.content}>
        <CallerInfo
          status={
            <span className={styles.status}>
              <img src="/assets/icons/call-ended.svg" alt="" />
              {formatCallTime(seconds)} Call ended
            </span>
          }
          name={callerName}
          number={callerNumber}
        />

        <div className={styles.bottom}>
          <div className={styles.contact}>
            <img src="/assets/icons/call-contact.svg" alt="" />
            View contact
          </div>
          <div className={styles.buttons}>
            <div className={`${styles.button} ${styles.green}`}>
              <img src="/assets/icons/call-back.svg" width={33} height={33} alt="" />
            </div>
            <div className={`${styles.button} ${styles.blue}`}>
              <img src="/assets/icons/call-message.svg" width={30} height={30} alt="" />
            </div>
            <div className={`${styles.button} ${styles.green}`}>
              <img src="/assets/icons/call-video.svg" width={30} height={23} alt="" />
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

export default CallEnded
