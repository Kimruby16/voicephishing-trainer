import type { ReactNode } from 'react'
import StatusBar from './StatusBar.tsx'
import { isNative } from '../../lib/native.ts'
import styles from './PhoneFrame.module.scss'

type PhoneFrameProps = {
  children: ReactNode
}

// 앱(Android)에서는 실제 상태바·내비게이션 바가 있으므로 시안용 가짜 상태바와 홈 바를 그리지 않는다.
function PhoneFrame({ children }: PhoneFrameProps) {
  return (
    <div className={isNative ? `${styles.page} ${styles.native}` : styles.page}>
      <div className={styles.frame}>
        {!isNative && <StatusBar />}
        <div className={styles.content}>{children}</div>
        {!isNative && <div className={styles.homeBar} />}
      </div>
    </div>
  )
}

export default PhoneFrame
