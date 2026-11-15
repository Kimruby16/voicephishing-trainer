import { formatCallTime } from '../../hooks/useCallTimer.ts'
import CallBackground from './CallBackground.tsx'
import CallerInfo from './CallerInfo.tsx'
import screen from './CallScreen.module.scss'
import styles from './InCall.module.scss'

// 실제 훈련의 Mute만 마이크에 연결하고 나머지 아이콘은 시안 표시를 유지한다.
const controls = [
  { label: 'Record', icon: '/assets/icons/call-record.svg', size: [30, 34] },
  { label: 'Mute', icon: '/assets/icons/call-mute.svg', size: [33, 33] },
  { label: 'Galaxy Buds', icon: '/assets/icons/call-buds.svg', size: [36, 36], active: true },
  { label: 'Speaker', icon: '/assets/icons/call-speaker.svg', size: [34, 36] },
  { label: 'Keypad', icon: '/assets/icons/call-keypad.svg', size: [39, 38] },
  { label: 'More', icon: '/assets/icons/call-more.svg', size: [34, 34] },
]

type InCallProps = {
  callerName: string
  callerNumber: string
  seconds: number
  // Red Flag를 입력할 때마다 바뀌는 값. 바뀌면 안내 문구를 다시 보여준다.
  redFlagCount: number
  // 튜토리얼에서는 상태 줄 자리에 진행바가 있어서 숨긴다.
  showStatus?: boolean
  onEnd: () => void
  connectionLabel?: string
  muted?: boolean
  muteDisabled?: boolean
  onToggleMute?: () => void
  needsAudio?: boolean
  onStartAudio?: () => void
}

function InCall({ callerName, callerNumber, seconds, redFlagCount, showStatus = true, onEnd,
  connectionLabel, muted = false, muteDisabled = false, onToggleMute, needsAudio = false, onStartAudio }: InCallProps) {
  return (
    <div className={screen.screen}>
      <CallBackground dimmed />
      <div className={screen.content}>
        <CallerInfo
          status={
            showStatus && (
              <span className={styles.status}>
                <img className={styles.statusIcon} src="/assets/icons/call-status.svg" alt="" />
                <span role="status">{connectionLabel ?? formatCallTime(seconds)}</span>
              </span>
            )
          }
          name={callerName}
          number={callerNumber}
        />
        {showStatus && <img className={styles.video} src="/assets/icons/call-video-small.svg" alt="" />}
        {needsAudio && (
          <button type="button" className={styles.playAudio} onClick={onStartAudio}>
            상대방 음성 듣기
          </button>
        )}

        {redFlagCount > 0 && (
          <p key={redFlagCount} className={styles.toast}>
            수상한 말을 표시했어요
          </p>
        )}

        <div className={styles.bottom}>
          <div className={styles.grid}>
            <div className={styles.assist}>
              <img src="/assets/icons/call-assist.svg" alt="" />
            </div>
            {controls.map((control) => (
              <div key={control.label} className={styles.control}>
                {control.label === 'Mute' && onToggleMute ? (
                  <button type="button" className={muted ? `${styles.controlButton} ${styles.muted}` : styles.controlButton}
                    aria-label="마이크 음소거" aria-pressed={muted} disabled={muteDisabled} onClick={onToggleMute}>
                    <img src={control.icon} width={control.size[0]} height={control.size[1]} alt="" />
                  </button>
                ) : (
                  <div className={control.active ? `${styles.controlButton} ${styles.active}` : styles.controlButton}>
                    <img src={control.icon} width={control.size[0]} height={control.size[1]} alt="" />
                  </div>
                )}
                {control.label}
              </div>
            ))}
          </div>
          <button type="button" className={styles.end} onClick={onEnd} aria-label="통화 종료">
            <img src="/assets/icons/call-end.svg" alt="" />
          </button>
        </div>
      </div>
    </div>
  )
}

export default InCall
