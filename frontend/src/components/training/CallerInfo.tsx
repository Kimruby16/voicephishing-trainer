import type { ReactNode } from 'react'
import styles from './CallScreen.module.scss'

type CallerInfoProps = {
  status: ReactNode
  name: string
  number: string
}

// 화면 위쪽의 상태 줄, 발신자 이름, 번호
function CallerInfo({ status, name, number }: CallerInfoProps) {
  return (
    <>
      <div className={styles.status}>{status}</div>
      <h1 className={styles.name}>{name}</h1>
      <p className={styles.number}>Mobile&nbsp;&nbsp;{number}</p>
    </>
  )
}

export default CallerInfo
