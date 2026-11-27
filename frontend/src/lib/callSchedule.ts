import { loadRandomCall, loadTutorialDone } from './settingsStorage.ts'
import { cancelCall, isNative, scheduleCall } from './native.ts'
import { getNextScenario, type NextScenario } from './api.ts'
import { DEFAULT_CALLER_NUMBER, DEFAULT_SCENARIO_ID } from '../mocks/scenario.ts'

// 앱의 "아무때나 전화오기" 예약. FCM 없이 앱이 시각을 정하고, 시나리오는 예약할 때 서버에 묻는다 (울리기 몇 시간 전이라 생성이 끝나 있다).
// - 09:00 ~ 21:50 사이 무작위 시각
// - 며칠에 한 번: 전화가 온 날로부터 1~3일 뒤 중 하루. 처음 켤 때는 오늘(시간이 남았으면)부터 3일 중 하루

const NEXT_CALL_KEY = 'vpt.v1.nextCallAt'
// 다음 예약 전화의 시나리오 (서버 응답)
const NEXT_SCENARIO_KEY = 'vpt.v1.nextCallScenario'
// 시각이 지나 새 예약으로 넘어간 전화(= 방금 울린 전화)의 시나리오.
// 알림을 눌러 앱이 열리면 받기 전에 새 예약이 잡히므로, 울린 전화의 시나리오를 여기로 옮겨 둔다.
const RANG_SCENARIO_KEY = 'vpt.v1.rangCallScenario'
// 서버에서 받지 못했을 때 쓰는 기본 시나리오 (서버 scenarios/default.json과 같은 값)
const FALLBACK_SCENARIO: NextScenario = {
  scenarioId: DEFAULT_SCENARIO_ID,
  callerNumber: DEFAULT_CALLER_NUMBER,
}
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

// 저장된 시나리오를 읽는다. 없거나 형식이 깨졌으면 기본 시나리오.
function loadScenario(key: string): NextScenario {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? 'null')
    if (saved?.scenarioId && saved.callerNumber) return saved
  } catch {
    // 저장 공간이 막혔거나 값이 깨졌으면 기본 시나리오를 쓴다.
  }
  return FALLBACK_SCENARIO
}

function saveScenario(key: string, scenario: NextScenario | null) {
  try {
    if (scenario === null) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify(scenario))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}

// 지금 울린 전화의 시나리오 (수신 화면 번호·받기 버튼의 ID). 예약 시각이 지났는데 아직 새 예약이 안 잡혔으면
// "다음 예약"이 곧 울린 전화이고, 새 예약이 이미 잡혔으면 옮겨 둔 "울린 전화" 쪽이 맞다.
export function loadRingingScenario() {
  const key = loadNextCallAt() <= Date.now() ? NEXT_SCENARIO_KEY : RANG_SCENARIO_KEY
  return loadScenario(key)
}

// 기기 알람 등록. 모르는 번호처럼 이름 자리에 번호를 띄우고 아래 번호 줄은 비운다.
function registerAlarm(next: number, scenario: NextScenario) {
  void scheduleCall(Math.ceil((next - Date.now()) / 1000), {
    callerName: scenario.callerNumber,
    callerNumber: '',
  })
}

// 토글·튜토리얼 상태에 맞게 예약을 맞춘다. 앱을 열거나 화면을 옮길 때마다 불러도 된다.
// 이미 정한 시각이 아직 안 왔으면 그 시각으로 다시 등록한다 (폰을 재부팅하면 기기 알람이 지워지므로).
// 정한 시각이 지났으면 전화가 왔거나 훈련 중이라 건너뛴 것이므로 새로 고른다 (그날 지났으면 다음 날부터).
export function syncCallSchedule() {
  if (!isNative) return

  if (!loadRandomCall() || !loadTutorialDone()) {
    saveNextCallAt(null)
    saveScenario(NEXT_SCENARIO_KEY, null)
    void cancelCall()
    return
  }

  const now = Date.now()
  const previous = loadNextCallAt()
  if (previous > now) {
    // 아직 안 온 예약: 저장해 둔 시나리오로 다시 등록
    registerAlarm(previous, loadScenario(NEXT_SCENARIO_KEY))
    return
  }

  // 새 예약. 지난 예약(방금 울린 전화)의 시나리오는 받기 버튼용으로 옮겨 둔다.
  if (previous > 0) saveScenario(RANG_SCENARIO_KEY, loadScenario(NEXT_SCENARIO_KEY))
  const next = pickNextCallAt(new Date(now), previous > 0 && isSameDay(previous, now))
  saveNextCallAt(next)
  saveScenario(NEXT_SCENARIO_KEY, null)

  // 알람은 기본 시나리오로 먼저 등록한다. 요청이 늦거나 그 사이 앱을 닫아도 예약은 남게 하려는 것.
  // 시각을 위에서 바로 저장했으므로, 동시에 또 불려도 이미 예약이 있는 것으로 보고 요청을 다시 보내지 않는다.
  registerAlarm(next, FALLBACK_SCENARIO)

  // 서버가 정한 시나리오를 받으면 저장하고, 그 발신자로 알람을 다시 등록한다.
  // 실패하면(서버 꺼짐·네트워크) 기본 시나리오 그대로 둔다.
  getNextScenario()
    .then((scenario) => {
      // 기다리는 사이 토글을 끄거나 예약이 바뀌었으면 반영하지 않는다.
      if (loadNextCallAt() !== next) return
      console.info('[scenario] 다음 전화 시나리오 받음', scenario, '예약 시각', new Date(next).toLocaleString())
      saveScenario(NEXT_SCENARIO_KEY, scenario)
      registerAlarm(next, scenario)
    })
    .catch((error) => console.warn('[scenario] 다음 전화 시나리오를 받지 못해 기본 시나리오로 예약', error))
}
