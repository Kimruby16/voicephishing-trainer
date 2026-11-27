import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import Button from '../components/ui/Button.tsx'
import { useFitScale } from '../hooks/useFitScale.ts'
import type { TrainingStartState } from '../hooks/useTrainingFlow.ts'
import { loadResults } from '../lib/resultStorage.ts'
import { loadRandomCall, saveRandomCall } from '../lib/settingsStorage.ts'
import { requestNotificationPermission } from '../lib/notification.ts'
import { syncCallSchedule } from '../lib/callSchedule.ts'
import { getNextScenario, type NextScenario } from '../lib/api.ts'
import { DEFAULT_CALLER_NUMBER, DEFAULT_SCENARIO_ID } from '../mocks/scenario.ts'
import styles from './HomePage.module.scss'

const SCENE_HEIGHT = 400

// 기포 위치·크기·투명도 (캔버스 좌표)
const bubbles = [
  { top: 294, left: 30, size: 8, opacity: 1 },
  { top: 325, left: 157, size: 15, opacity: 0.73 },
  { top: 264, left: 58, size: 10, opacity: 0.73 },
  { top: 285, left: 123, size: 3, opacity: 0.73 },
  { top: 285, left: 131, size: 4, opacity: 0.73 },
  { top: 356, left: 160, size: 4, opacity: 0.73 },
  { top: 252, left: 113, size: 22, opacity: 0.83 },
  { top: 229, left: 105, size: 17, opacity: 0.78 },
  { top: 207, left: 114, size: 17, opacity: 0.76 },
  { top: 332, left: 35, size: 21, opacity: 0.7 },
  { top: 385, left: 41, size: 15, opacity: 0.81 },
  { top: 399, left: 54, size: 11, opacity: 0.54 },
]

// 홈 화면이 열릴 때 미리 요청해 둔 시나리오. 서버는 요청을 받고 만들기 시작하므로, 누를 때까지의 시간만큼 생성이 앞선다.
// 탭을 오갈 때마다 새로 만들지 않도록 쓰기 전까지 모듈에 둔다.
let prefetched: Promise<NextScenario> | null = null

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
  // 시나리오를 받는 동안 버튼을 막아, 연타로 서버에 두 번 요청하지 않게 한다.
  const [starting, setStarting] = useState(false)
  // 시나리오를 받는 사이 홈을 떠났으면(화면 이동·예약 전화 수신) 훈련 화면으로 보내지 않는다.
  const onHome = useRef(true)
  useEffect(() => {
    onHome.current = true
    if (!prefetched) {
      prefetched = getNextScenario()
      // 누르기 전에 실패해도 처리되지 않은 거부로 남지 않게 한다. 누를 때 기본 시나리오로 바꾼다.
      prefetched.catch(() => {})
    }
    return () => {
      onHome.current = false
    }
  }, [])

  // 미리 받아 둔 시나리오로 훈련을 시작한다. 받지 못하면(서버 꺼짐 등) 기본 시나리오.
  const startTraining = async () => {
    setStarting(true)
    // 미리 받기가 실패했으면(앱을 막 켜서 네트워크가 없었음 등) 누를 때 다시 요청한다.
    const pending = prefetched?.catch(() => getNextScenario()) ?? getNextScenario()
    prefetched = null
    const scenario = await pending.catch((error) => {
      console.warn('[scenario] 훈련 시나리오를 받지 못해 기본 시나리오로 시작', error)
      return { scenarioId: DEFAULT_SCENARIO_ID, callerNumber: DEFAULT_CALLER_NUMBER }
    })
    if (!onHome.current) return
    const startState: TrainingStartState = { startTraining: true, scenario }
    navigate('/training', { state: startState })
  }

  const toggleRandomCall = () => {
    // 다른 탭에 있을 때 전화를 알리려면 알림 권한이 필요하다.
    if (!randomCall) requestNotificationPermission()
    saveRandomCall(!randomCall)
    setRandomCall(!randomCall)
    // 앱: 켜면 다음 전화 시각을 예약하고, 끄면 취소한다.
    syncCallSchedule()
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
          {/* 배를 물보다 먼저 그려, 선체 아랫부분이 물결 뒤로 잠겨 보이게 한다. */}
          <img className={styles.boat} src="/assets/images/fisherman-boat.png" alt="" />
          <img className={`${styles.water} ${styles.waterLeft}`} src="/assets/images/underwater-bg.png" alt="" />
          <img className={`${styles.water} ${styles.waterCenter}`} src="/assets/images/underwater-bg.png" alt="" />
          <img className={`${styles.water} ${styles.waterRight}`} src="/assets/images/underwater-bg.png" alt="" />
          <img className={styles.bag} src="/assets/images/money-bag.png" alt="" />
          {/* Figma 원본의 C자 곡선에서 줄 끝을 갈고리로 자연스럽게 연결 */}
          <svg className={styles.line} width="360" height="400" viewBox="0 0 360 400" fill="none" aria-hidden="true">
            <path
              d="M268 31C314 78 327 137 304 188C279 241 207 279 103 320V327C103 332 100 335 96 334C92 333 91 329 94 326"
              stroke="#A9B9CC"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity="0.95"
            />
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
        <Button icon="/assets/icons/phone.svg" onClick={startTraining} disabled={starting}>
          보이스피싱 훈련하기
        </Button>
      </div>
    </div>
  )
}

export default HomePage
