import type { ReactNode } from 'react'
import StatusBar from './StatusBar.tsx'
import styles from './PhoneFrame.module.scss'

type PhoneFrameProps = {
  children: ReactNode
}

function PhoneFrame({ children }: PhoneFrameProps) {
  return (
    <div className={styles.page}>
      <div className={styles.frame}>
        <StatusBar />
        <div className={styles.content}>{children}</div>
        <div className={styles.homeBar} />
      </div>
    </div>
  )
}

export default PhoneFrame
