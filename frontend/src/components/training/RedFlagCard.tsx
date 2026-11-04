import { useState } from 'react'
import type { RedFlag } from '../../types/training.ts'
import styles from './RedFlagCard.module.scss'

type RedFlagCardProps = {
  redFlag: RedFlag
  variant: 'missed' | 'found'
  defaultOpen?: boolean
}

function RedFlagCard({ redFlag, variant, defaultOpen = false }: RedFlagCardProps) {
  const [open, setOpen] = useState(defaultOpen)

  return (
    <div className={styles[variant]}>
      <button type="button" className={styles.header} onClick={() => setOpen(!open)} aria-expanded={open}>
        {variant === 'found' && (
          <span className={styles.check}>
            <img src="/assets/icons/result-check.svg" alt="" />
          </span>
        )}
        <span className={styles.title}>{redFlag.title}</span>
        <img
          className={styles.chevron}
          src={open ? '/assets/icons/chevron-up.svg' : '/assets/icons/chevron-down.svg'}
          alt=""
        />
      </button>

      {open && (
        <>
          <p className={styles.quote}>{redFlag.quote}</p>
          {/* 실제 음성은 백엔드 연결 후 재생한다. */}
          <button type="button" className={styles.replay}>
            <img src="/assets/icons/result-speaker.svg" alt="" />
            다시 듣기
          </button>
          <div className={styles.section}>
            <p className={styles.label}>왜 위험한가요?</p>
            <p className={styles.body}>{redFlag.why}</p>
          </div>
          <div className={styles.section}>
            <p className={styles.label}>이렇게 하세요</p>
            <p className={styles.body}>{redFlag.howTo}</p>
          </div>
        </>
      )}
    </div>
  )
}

export default RedFlagCard
