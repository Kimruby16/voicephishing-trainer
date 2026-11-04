import { useState } from 'react'
import PageHeader from '../components/ui/PageHeader.tsx'
import ListItem from '../components/ui/ListItem.tsx'
import { mockScenario } from '../mocks/scenario.ts'
import type { RedFlagId } from '../types/training.ts'
import page from './TabPage.module.scss'
import styles from './PreventionPage.module.scss'

// 앞면은 수상한 말, 뒷면은 대처 방법. 카드를 누르면 뒤집힌다.
function PreventionPage() {
  const [flipped, setFlipped] = useState<RedFlagId[]>([])

  const toggle = (id: RedFlagId) =>
    setFlipped((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]))

  return (
    <div className={`${page.page} ${styles.page}`}>
      <PageHeader title="보이스피싱 예방 수칙" sub="카드를 누르면 수칙이 나와요" />
      <div className={page.list}>
        {mockScenario.redFlags.map((flag, index) => {
          const isBack = flipped.includes(flag.id)
          return (
            <button key={flag.id} type="button" className={styles.flip} onClick={() => toggle(flag.id)}>
              <span className={isBack ? `${styles.inner} ${styles.flipped}` : styles.inner}>
                <span className={isBack ? `${styles.card} ${styles.hidden}` : styles.card} aria-hidden={isBack}>
                  <span className={styles.badge}>수상한 말 {index + 1}</span>
                  <span className={styles.body}>{flag.title}</span>
                  {index === 0 && flipped.length === 0 && (
                    <span className={styles.tap}>
                      뒤집기
                      <img src="/assets/icons/tap-hand.svg" alt="" />
                    </span>
                  )}
                </span>
                <span className={isBack ? `${styles.card} ${styles.back}` : `${styles.card} ${styles.back} ${styles.hidden}`} aria-hidden={!isBack}>
                  <span className={styles.badge}>이렇게 하세요</span>
                  <span className={styles.body}>{flag.howTo}</span>
                </span>
              </span>
            </button>
          )
        })}

        <ListItem
          to="tel:112"
          strong
          leading={
            <span className={styles.phone}>
              <img src="/assets/icons/phone.svg" alt="" />
            </span>
          }
        >
          <span className={page.itemSub}>의심되면 바로 전화하세요</span>
          <span className={page.itemTitle}>신고·상담 112</span>
        </ListItem>
      </div>
    </div>
  )
}

export default PreventionPage
