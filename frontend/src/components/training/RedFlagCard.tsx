import { useState } from 'react'
import type { RfGuide } from '../../lib/rfRules.ts'
import styles from './RedFlagCard.module.scss'

type RedFlagCardProps = {
  // 카드 문구(lib/rfRules.ts)와 AI가 실제로 한 말
  redFlag: RfGuide & { quote: string }
  variant: 'missed' | 'found'
  defaultOpen?: boolean
}

function RedFlagCard({ redFlag, variant, defaultOpen = false }: RedFlagCardProps) {
  const [open, setOpen] = useState(defaultOpen)

  return (
    <div className={styles[variant]}>
      <button type="button" className={styles.header} onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className={styles.title}>{redFlag.title}</span>
        <img
          className={styles.chevron}
          src={open ? '/assets/icons/chevron-up.svg' : '/assets/icons/chevron-down.svg'}
          alt=""
        />
      </button>

      {open && (
        <>
          <div className={styles.quote}>
            <p>"{redFlag.quote}"</p>
            {/* 실제 음성은 백엔드 연결 후 재생한다. */}
            <button type="button" className={styles.replay}>
              <img src="/assets/icons/result-speaker.svg" alt="" />
              다시 듣기
            </button>
          </div>
          <div className={styles.section}>
            <p className={styles.label}>위험한 이유</p>
            <p className={styles.body}>{redFlag.why}</p>
          </div>
          <div className={styles.section}>
            <p className={styles.label}>대응 방법</p>
            <p className={styles.body}>{redFlag.howTo}</p>
          </div>
          <div className={styles.section}>
            <p className={`${styles.label} ${styles.remember}`}>기억할 것!</p>
            <p className={styles.body}>{redFlag.remember}</p>
          </div>
        </>
      )}
    </div>
  )
}

export default RedFlagCard
