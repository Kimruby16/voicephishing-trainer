import type { ReactNode } from 'react'
import styles from './TutorialGuide.module.scss'

type TutorialGuideProps = {
  // 안내 카드 위치 (화면 맨 위에서의 거리, Figma 기준)
  top: number
  children: ReactNode
  highlightAccept?: boolean
}

// 통화 화면 위에 어두운 막과 안내 카드를 띄운다.
function TutorialGuide({ top, children, highlightAccept = false }: TutorialGuideProps) {
  return (
    <>
      <div className={highlightAccept ? `${styles.dim} ${styles.acceptHole}` : styles.dim} />
      {highlightAccept && <div className={styles.ring} />}
      <div className={styles.card} style={{ top }}>
        {children}
      </div>
    </>
  )
}

export default TutorialGuide
