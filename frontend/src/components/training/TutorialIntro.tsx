import { Fragment } from 'react'
import { useFitScale } from '../../hooks/useFitScale.ts'
import styles from './TutorialIntro.module.scss'

const POSTER_HEIGHT = 624

// 연도별 피해액 막대 (카드 기준 좌표)
const bars = [
  { year: '2023년', value: '4천억', left: 48, top: 232, height: 42, valueTop: 197 },
  { year: '2024년', value: '8천억', left: 122, top: 193, height: 81, valueTop: 157 },
  { year: '2025년', value: '1조 2천억', left: 200, top: 148, height: 126, valueTop: 113, red: true },
]

type TutorialIntroProps = {
  onStart: () => void
}

function TutorialIntro({ onStart }: TutorialIntroProps) {
  const [posterRef, scale] = useFitScale<HTMLDivElement>(POSTER_HEIGHT)

  return (
    <div className={styles.intro}>
      <div ref={posterRef} className={styles.posterArea}>
        <div className={styles.canvas} style={{ transform: `translateX(-50%) scale(${scale})` }}>
          <img className={styles.photo} src="/assets/images/intro-bg.png" alt="" />
          <h1 className={styles.title}>
            알면서도 당하는
            <br />
            보이스피싱
          </h1>

          <div className={styles.chart}>
            <p className={styles.chartTitle}>연도별 보이스피싱 피해액</p>
            {bars.map((bar) => (
              <Fragment key={bar.year}>
                <span
                  className={bar.red ? `${styles.bar} ${styles.barRed}` : styles.bar}
                  style={{ left: bar.left, top: bar.top, height: bar.height }}
                />
                <span
                  className={bar.red ? `${styles.value} ${styles.valueRed}` : styles.value}
                  style={{ left: bar.left - 18, top: bar.valueTop }}
                >
                  {bar.value}
                </span>
                <span className={styles.year} style={{ left: bar.left }}>
                  {bar.year}
                </span>
              </Fragment>
            ))}
            <span className={styles.baseline} />
            <img className={styles.arrow} src="/assets/images/intro-chart-arrow.png" alt="" />
            <div className={styles.tag}>
              <span className={styles.tagSmall}>2년만에</span>
              <span className={styles.tagLarge}>2.8배 증가</span>
            </div>
            <p className={styles.source}>자료 : 경찰청, 금융감독원, 손명수 의원실</p>
          </div>
        </div>
      </div>

      <div className={styles.footer}>
        <button type="button" className={styles.cta} onClick={onStart}>
          보이스피싱 훈련하기
        </button>
      </div>
    </div>
  )
}

export default TutorialIntro
