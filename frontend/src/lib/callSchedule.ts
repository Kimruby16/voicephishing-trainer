import { loadRandomCall, loadTutorialDone } from './settingsStorage.ts'
import { cancelCall, isNative, scheduleCall } from './native.ts'
import { mockScenario } from '../mocks/scenario.ts'

// 앱의 "아무때나 전화오기" 예약 (3단계에서 백엔드 푸시로 바뀌기 전까지 앱 혼자 정한다)
// - 09:00 ~ 21:50 사이 무작위 시각
// - 며칠에 한 번: 전화가 온 날로부터 1~3일 뒤 중 하루. 처음 켤 때는 오늘(시간이 남았으면)부터 3일 중 하루
// - 테스트 빌드(npm run build:test)에서는 쓰지 않고, 앱을 벗어나면 30초 뒤 전화가 온다 (useRandomCall)

export const CALL_TEST_MODE = import.meta.env.VITE_CALL_TEST === 'true'

const NEXT_CALL_KEY = 'vpt.v1.nextCallAt'
const WINDOW_START_MIN = 9 * 60
const WINDOW_END_MIN = 21 * 60 + 50
const GAP_DAYS = 3
// 예약 직후 바로 울리지 않게 최소 간격을 둔다.
const MIN_LEAD_MS = 60_000

// base 날짜에서 offsetDays일 뒤, 자정부터 minutes분이 지난 시각
function timeOnDay(base: Date, offsetDays: number, minutes: number) {
  const day = new Date(base)
  day.setHours(0, 0, 0, 0)
  day.setDate(day.getDate() + offsetDays)
  day.setMinutes(minutes)
  return day.getTime()
}

function isSameDay(a: number, b: number) {
  return new Date(a).toDateString() === new Date(b).toDateString()
}

function pickNextCallAt(now: Date, calledToday: boolean) {
  const firstDay = calledToday ? 1 : 0
  const ranges: [number, number][] = []
  for (let offset = firstDay; offset < firstDay + GAP_DAYS; offset++) {
    const start = Math.max(timeOnDay(now, offset, WINDOW_START_MIN), now.getTime() + MIN_LEAD_MS)
    const end = timeOnDay(now, offset, WINDOW_END_MIN)
    if (start < end) ranges.push([start, end])
  }
  const [start, end] = ranges[Math.floor(Math.random() * ranges.length)]
  return start + Math.floor(Math.random() * (end - start))
}

function loadNextCallAt() {
  try {
    return Number(localStorage.getItem(NEXT_CALL_KEY)) || 0
  } catch {
    return 0
  }
}

function saveNextCallAt(time: number | null) {
  try {
    if (time === null) localStorage.removeItem(NEXT_CALL_KEY)
    else localStorage.setItem(NEXT_CALL_KEY, String(time))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}

// 토글·튜토리얼 상태에 맞게 예약을 맞춘다. 앱을 열거나 화면을 옮길 때마다 불러도 된다.
// 이미 정한 시각이 아직 안 왔으면 그 시각으로 다시 등록한다 (폰을 재부팅하면 기기 알람이 지워지므로).
// 정한 시각이 지났으면 전화가 왔거나 훈련 중이라 건너뛴 것이므로 새로 고른다 (그날 지났으면 다음 날부터).
export function syncCallSchedule() {
  if (!isNative || CALL_TEST_MODE) return

  if (!loadRandomCall() || !loadTutorialDone()) {
    saveNextCallAt(null)
    void cancelCall()
    return
  }

  const now = Date.now()
  let next = loadNextCallAt()
  if (next <= now) {
    next = pickNextCallAt(new Date(now), next > 0 && isSameDay(next, now))
    saveNextCallAt(next)
  }
  void scheduleCall(Math.ceil((next - now) / 1000), {
    callerName: mockScenario.callerName,
    callerNumber: mockScenario.callerNumber,
  })
}
