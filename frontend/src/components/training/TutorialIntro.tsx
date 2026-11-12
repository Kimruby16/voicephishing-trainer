import { Fragment, useEffect, useRef, useState } from 'react'
import styles from './TutorialIntro.module.scss'

const POSTER_WIDTH = 360
const POSTER_HEIGHT = 624

// 연도별 피해액 막대 (카드 기준 좌표)
const bars = [
  { year: '2023년', value: '4천억', left: 54, top: 260, height: 47, valueTop: 221 },
  { year: '2024년', value: '8천억', left: 137, top: 216, height: 91, valueTop: 176 },
  { year: '2025년', value: '1조 2천억', left: 224, top: 166, height: 141, valueTop: 127, red: true },
]

type TutorialIntroProps = {
  onStart: () => void
}

function TutorialIntro({ onStart }: TutorialIntroProps) {
  const posterRef = useRef<HTMLDivElement>(null)
  const [scale, setScale] = useState(1)

  // 폭과 높이 중 더 빠듯한 쪽에 맞춰 캔버스 전체를 같은 배율로 늘리거나 줄인다.
  useEffect(() => {
    const element = posterRef.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect
      setScale(Math.min(width / POSTER_WIDTH, height / POSTER_HEIGHT))
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  return (
    <div className={styles.intro}>
      <div ref={posterRef} className={styles.posterArea}>
        <img className={styles.photo} src="/assets/images/intro-bg.jpg" alt="" />
        <div className={styles.canvas} style={{ transform: `translateX(-50%) scale(${scale})` }}>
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
                  style={{ left: bar.left - 20, top: bar.valueTop }}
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
