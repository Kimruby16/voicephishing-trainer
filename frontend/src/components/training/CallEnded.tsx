import { formatCallTime } from '../../hooks/useCallTimer.ts'
import CallerInfo from './CallerInfo.tsx'
import screen from './CallScreen.module.scss'
import styles from './CallEnded.module.scss'

type CallEndedProps = {
  callerName: string
  callerNumber: string
  seconds: number
}

// 통화 종료 화면. 버튼은 시안 재현용 장식이며 안내 음성(call-notice.mp3)이 끝나면 결과 화면으로 넘어간다.
// 소리를 끈 사용자도 알 수 있게 안내 음성과 같은 문구를 글자로도 띄운다.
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

        <p className={styles.notice}>
          해당 전화는 AI로 생성된
          <br />
          모의 전화였습니다
        </p>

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
