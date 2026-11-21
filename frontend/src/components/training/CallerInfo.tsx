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
      {/* 모르는 번호는 이름 자리에 번호가 떠서 이 줄은 비운다. 줄 높이는 남겨 화면 배치를 그대로 둔다. */}
      <p className={styles.number}>{number ? <>Mobile&nbsp;&nbsp;{number}</> : ' '}</p>
    </>
  )
}

export default CallerInfo
