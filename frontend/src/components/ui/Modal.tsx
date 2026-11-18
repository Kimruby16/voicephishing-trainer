import type { ReactNode } from 'react'
import styles from './Modal.module.scss'

type ModalProps = {
  title: ReactNode
  description?: string
  children?: ReactNode
  actions: ReactNode
}

// PhoneFrame 안을 덮는 확인 창. 열고 닫기는 부모가 렌더링 여부로 정한다.
function Modal({ title, description, children, actions }: ModalProps) {
  return (
    <div className={styles.dim}>
      <div className={styles.dialog} role="dialog" aria-modal="true">
        <h2 className={styles.title}>{title}</h2>
        {description && <p className={styles.description}>{description}</p>}
        {children}
        <div className={styles.actions}>{actions}</div>
      </div>
    </div>
  )
}

export default Modal
