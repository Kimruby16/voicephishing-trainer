import type { ReactNode } from 'react'
import styles from './TutorialScreen.module.scss'

type TutorialScreenProps = {
  // 화면 맨 위에서 제목까지의 거리 (Figma 기준)
  titleTop: number
  title: ReactNode
  sub?: ReactNode
  subClassName?: string
  children?: ReactNode
  footer?: ReactNode
}

function TutorialScreen({ titleTop, title, sub, subClassName, children, footer }: TutorialScreenProps) {
  return (
    <div className={styles.screen} style={{ paddingTop: titleTop }}>
      <h1 className={styles.title}>{title}</h1>
      {sub && <p className={subClassName ? `${styles.sub} ${subClassName}` : styles.sub}>{sub}</p>}
      <div className={styles.content}>{children}</div>
      {footer && <div className={styles.footer}>{footer}</div>}
    </div>
  )
}

export default TutorialScreen
