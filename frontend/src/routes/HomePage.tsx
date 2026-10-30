import { useState } from 'react'
import { useNavigate } from 'react-router'
import Button from '../components/ui/Button.tsx'
import { useFitScale } from '../hooks/useFitScale.ts'
import type { TrainingStartState } from '../hooks/useTrainingFlow.ts'
import { loadResults } from '../lib/resultStorage.ts'
import { loadRandomCall, saveRandomCall } from '../lib/settingsStorage.ts'
import { requestNotificationPermission } from '../lib/notification.ts'
import styles from './HomePage.module.scss'

const SCENE_HEIGHT = 400

// 기포 위치·크기·투명도 (캔버스 좌표)
const bubbles = [
  { top: 267, left: 30, size: 8, opacity: 1 },
  { top: 298, left: 157, size: 15, opacity: 0.73 },
  { top: 237, left: 58, size: 10, opacity: 0.73 },
  { top: 258, left: 123, size: 3, opacity: 0.73 },
  { top: 258, left: 131, size: 4, opacity: 0.73 },
  { top: 329, left: 160, size: 4, opacity: 0.73 },
  { top: 225, left: 113, size: 22, opacity: 0.83 },
  { top: 202, left: 105, size: 17, opacity: 0.78 },
  { top: 180, left: 114, size: 17, opacity: 0.76 },
  { top: 305, left: 35, size: 21, opacity: 0.7 },
  { top: 358, left: 41, size: 15, opacity: 0.81 },
  { top: 372, left: 54, size: 11, opacity: 0.54 },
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
  const [sceneRef, scale] = useFitScale<HTMLDivElement>(SCENE_HEIGHT)
  const [weeklyCount] = useState(countThisWeek)
  const [randomCall, setRandomCall] = useState(loadRandomCall)
  const startState: TrainingStartState = { startTraining: true }

  const toggleRandomCall = () => {
    // 다른 탭에 있을 때 전화를 알리려면 알림 권한이 필요하다.
    if (!randomCall) requestNotificationPermission()
    saveRandomCall(!randomCall)
    setRandomCall(!randomCall)
  }

  return (
    <div className={styles.home}>
      <div className={styles.header}>
        <p className={styles.weekly}>
          이번 주 훈련 <em>{weeklyCount}번</em> 했어요.
        </p>
        <button type="button" className={styles.toggle} onClick={toggleRandomCall} aria-pressed={randomCall}>
          아무때나 전화오기
          <span className={randomCall ? `${styles.switch} ${styles.on}` : styles.switch} />
        </button>
      </div>

      <div ref={sceneRef} className={styles.sceneArea}>
        <div className={styles.canvas} style={{ transform: `translateX(-50%) scale(${scale})` }}>
          <img className={`${styles.water} ${styles.waterLeft}`} src="/assets/images/underwater-bg.png" alt="" />
          <img className={`${styles.water} ${styles.waterCenter}`} src="/assets/images/underwater-bg.png" alt="" />
          <img className={`${styles.water} ${styles.waterRight}`} src="/assets/images/underwater-bg.png" alt="" />
          <img className={styles.boat} src="/assets/images/fisherman-boat.png" alt="" />
          <img className={styles.bag} src="/assets/images/money-bag.png" alt="" />
          {/* 낚싯대 끝 → 물 위의 찌 → 물속 → 돈주머니 매듭에 걸린 바늘 */}
          <svg className={styles.line} width="360" height="400" viewBox="0 0 360 400" fill="none" aria-hidden="true">
            <path d="M263 14Q302 72 300 155" stroke="rgba(255, 255, 255, 0.75)" strokeWidth="1.5" strokeLinecap="round" />
            <path d="M300 177Q205 204 87 264" stroke="rgba(230, 245, 255, 0.45)" strokeWidth="1.3" strokeLinecap="round" />
            <g className={styles.bobber}>
              <path d="M300 153V160" stroke="#3a3a3a" strokeWidth="1.4" strokeLinecap="round" />
              <circle cx="300" cy="153" r="1.6" fill="#ff5a4e" />
              <path d="M295 168a5 8 0 0 1 10 0Z" fill="#e53935" />
              {/* 물에 잠긴 아랫부분은 흐리게 */}
              <path d="M295 168a5 8 0 0 0 10 0Z" fill="#f5f5f5" opacity="0.4" />
              <path d="M295 168H305" stroke="#2b2b2b" strokeWidth="1" />
            </g>
            <g stroke="#c9ced6" strokeWidth="1.6" strokeLinecap="round" fill="none">
              <circle cx="87" cy="266" r="2" />
              <path d="M87 268V279Q87 285 82 285Q77 285 77 280" />
            </g>
          </svg>
          {bubbles.map((bubble, index) => (
            <img
              key={index}
              className={styles.bubble}
              src="/assets/images/bubble.png"
              style={{
                top: bubble.top,
                left: bubble.left,
                width: bubble.size,
                height: bubble.size,
                opacity: bubble.opacity,
                animationDelay: `${index * -0.37}s`,
              }}
              alt=""
            />
          ))}
          <p className={styles.speech}>
            훈련하고
            <br />
            낚싯줄 끊자!
          </p>
        </div>
      </div>

      <div className={styles.footer}>
        <Button icon="/assets/icons/phone.svg" onClick={() => navigate('/training', { state: startState })}>
          보이스피싱 훈련하기
        </Button>
      </div>
    </div>
  )
}

export default HomePage
