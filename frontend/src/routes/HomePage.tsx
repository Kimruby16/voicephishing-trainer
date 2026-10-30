import { useState } from 'react'
import { useNavigate } from 'react-router'
import Button from '../components/ui/Button.tsx'
import type { TrainingStartState } from '../hooks/useTrainingFlow.ts'
import { loadResults } from '../lib/resultStorage.ts'
import { loadRandomCall, saveRandomCall } from '../lib/settingsStorage.ts'
import styles from './HomePage.module.scss'

// 기포 위치·크기·투명도 (Figma 좌표 ÷ 1.905)
const bubbles = [
  { top: 417, left: 30, size: 8, opacity: 1 },
  { top: 448, left: 157, size: 15, opacity: 0.73 },
  { top: 387, left: 58, size: 10, opacity: 0.73 },
  { top: 408, left: 123, size: 3, opacity: 0.73 },
  { top: 408, left: 131, size: 4, opacity: 0.73 },
  { top: 479, left: 160, size: 4, opacity: 0.73 },
  { top: 375, left: 113, size: 22, opacity: 0.83 },
  { top: 352, left: 105, size: 17, opacity: 0.78 },
  { top: 330, left: 114, size: 17, opacity: 0.76 },
  { top: 455, left: 35, size: 21, opacity: 0.7 },
  { top: 508, left: 41, size: 15, opacity: 0.81 },
  { top: 522, left: 54, size: 11, opacity: 0.54 },
]

// 이번 주 월요일 0시 이후에 끝낸 훈련 수
const countThisWeek = () => {
  const monday = new Date()
  monday.setHours(0, 0, 0, 0)
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7))
  return loadResults().filter((result) => new Date(result.endedAt) >= monday).length
}

function HomePage() {
  const navigate = useNavigate()
  const [weeklyCount] = useState(countThisWeek)
  const [randomCall, setRandomCall] = useState(loadRandomCall)
  const startState: TrainingStartState = { startTraining: true }

  const toggleRandomCall = () => {
    saveRandomCall(!randomCall)
    setRandomCall(!randomCall)
  }

  return (
    <div className={styles.home}>
      <div className={styles.scene}>
        <img className={styles.water} src="/assets/images/underwater-bg.png" alt="" />
        <svg className={styles.line} width="360" height="780" viewBox="0 0 360 780" fill="none" aria-hidden="true">
          <path d="M218 166C292 198 290 335 148 450" stroke="#A9B9CC" strokeWidth="4.8" strokeLinecap="round" />
        </svg>
        <img className={styles.boat} src="/assets/images/fisherman-boat.png" alt="" />
        <img className={styles.bag} src="/assets/images/money-bag.png" alt="" />
        {bubbles.map((bubble, index) => (
          <img
            key={index}
            className={styles.bubble}
            src="/assets/images/bubble.png"
            style={{ top: bubble.top, left: bubble.left, width: bubble.size, height: bubble.size, opacity: bubble.opacity }}
            alt=""
          />
        ))}
        <p className={styles.speech}>
          훈련하고
          <br />
          낚싯줄 끊자!
        </p>
      </div>

      <p className={styles.weekly}>
        이번 주 훈련 <em>{weeklyCount}번</em> 했어요
      </p>

      <button type="button" className={styles.toggle} onClick={toggleRandomCall} aria-pressed={randomCall}>
        아무때나 전화오기
        <span className={randomCall ? `${styles.switch} ${styles.on}` : styles.switch} />
      </button>

      <Button className={styles.cta} icon="/assets/icons/phone.svg" onClick={() => navigate('/training', { state: startState })}>
        보이스피싱 훈련하기
      </Button>
    </div>
  )
}

export default HomePage
