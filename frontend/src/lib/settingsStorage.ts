import { ageGroup } from './birth.ts'

const RANDOM_CALL_KEY = 'vpt.v1.randomCall'
const TUTORIAL_DONE_KEY = 'vpt.v1.tutorialDone'
const AGE_CONFIRMED_KEY = 'vpt.v1.ageConfirmed'
// v2: 통화에서 알아낸 정보까지 보관하는 동의서. v1에만 동의한 사람은 다시 동의할 때까지 동의하지 않은 것으로 본다.
const PROFILE_CONSENT_KEY = 'vpt.v2.profileConsentAt'
const PROFILE_KEY = 'vpt.v1.profile'
const COLLECTED_PDA_KEY = 'vpt.v1.collectedPda'
// 휴대폰에 보관해도 되는 PDA 코드. 계좌·비밀번호·주민등록번호 같은 항목은 넣지 않는다.
const STORABLE_PDA = new Set([
  'PDA-001', 'PDA-002', 'PDA-003', 'PDA-004', 'PDA-005', 'PDA-006', 'PDA-009',
  'PDA-012', 'PDA-014', 'PDA-022', 'PDA-024', 'PDA-027', 'PDA-028', 'PDA-030',
])
// 통화 준비 요청(1회 4KB 제한)에 모두 실리도록 긴 값은 보관하지 않는다. 서버는 100자까지 받는다.
const MAX_VALUE_CHARS = 50

function loadFlag(key: string): boolean {
  try {
    return localStorage.getItem(key) === 'true'
  } catch {
    return false
  }
}

function saveFlag(key: string, value: boolean) {
  try {
    localStorage.setItem(key, String(value))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}

// "아무때나 전화오기" 토글. 저장된 값이 없으면 꺼진 상태로 시작한다.
export const loadRandomCall = () => loadFlag(RANDOM_CALL_KEY)
export const saveRandomCall = (enabled: boolean) => saveFlag(RANDOM_CALL_KEY, enabled)

// 튜토리얼을 끝냈는지. 끝내기 전에는 앱을 열면 튜토리얼부터 보여준다.
export const loadTutorialDone = () => loadFlag(TUTORIAL_DONE_KEY)
export const saveTutorialDone = () => saveFlag(TUTORIAL_DONE_KEY, true)

// 만 18세 이상 확인 여부. 나이 자체는 저장하지 않는다.
export const loadAgeConfirmed = () => loadFlag(AGE_CONFIRMED_KEY)
export const saveAgeConfirmed = () => saveFlag(AGE_CONFIRMED_KEY, true)

function saveText(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}

// 개인정보 수집·이용 동의 날짜 (동의받았다는 증빙)
export const saveProfileConsent = () => saveText(PROFILE_CONSENT_KEY, new Date().toISOString())

// 동의했는지: 동의 날짜가 저장돼 있으면 동의한 것
export function loadProfileConsent() {
  try {
    return localStorage.getItem(PROFILE_CONSENT_KEY) !== null
  } catch {
    return false
  }
}

export type Profile = { name: string; birth: string }

// 이름·생년월일. 이 휴대폰에만 저장한다.
export const saveProfile = (profile: Profile) => saveText(PROFILE_KEY, JSON.stringify(profile))

export function loadProfile(): Profile | null {
  try {
    const saved = localStorage.getItem(PROFILE_KEY)
    return saved ? (JSON.parse(saved) as Profile) : null
  } catch {
    return null
  }
}

// 휴대폰에 저장된 수집 정보 원본. 깨졌으면 없는 것으로 본다.
function readCollected(): object {
  try {
    return JSON.parse(localStorage.getItem(COLLECTED_PDA_KEY) ?? '{}') ?? {}
  } catch {
    return {}
  }
}

// 보관·읽기 모두 이 조건을 통과한 것만 쓴다: 허용 항목이고 값이 문자열이며, 직접 입력한 이름·생년월일이 있으면 그쪽이 우선이다.
function storable(values: object): Record<string, string> {
  const profile = loadProfile()
  return Object.fromEntries(
    Object.entries(values).filter(
      ([code, value]) =>
        STORABLE_PDA.has(code) &&
        typeof value === 'string' &&
        value.trim() !== '' &&
        value.length <= MAX_VALUE_CHARS &&
        !(code === 'PDA-001' && profile?.name) &&
        !(code === 'PDA-003' && profile?.birth),
    ),
  )
}

// 통화에서 알아낸 정보({ 'PDA-006': '수원시' }). 동의하지 않았으면 비어 있다. 사용자별 시나리오(#41)는 이 함수만 읽는다.
export const loadCollectedPda = (): Record<string, string> => (loadProfileConsent() ? storable(readCollected()) : {})

// 통화에서 알아낸 정보를 기존 값과 합쳐 보관한다. 같은 코드는 최신 값으로 덮는다.
export function saveCollectedPda(collected: Record<string, string>) {
  if (!loadProfileConsent()) return
  // 새 값을 먼저 걸러야 공백뿐인 값이 기존 값을 덮은 채 사라지지 않는다.
  const merged = storable({ ...readCollected(), ...storable(collected) })
  if (Object.keys(merged).length > 0) saveText(COLLECTED_PDA_KEY, JSON.stringify(merged))
}

// 사용자별 시나리오 요청(#41). 동의했으면 나이대와 이미 아는 항목의 코드만 보낸다. 실제 값은 통화를 준비할 때 보낸다.
export function scenarioRequest(): { ageGroup?: string; knownPda?: string[] } {
  if (!loadProfileConsent()) return {}
  const profile = loadProfile()
  const codes = new Set(Object.keys(loadCollectedPda()))
  if (profile) ['PDA-001', 'PDA-003'].forEach((code) => codes.add(code))
  const age = profile ? ageGroup(profile.birth) : null
  return { ...(age ? { ageGroup: age } : {}), ...(codes.size > 0 ? { knownPda: [...codes].sort() } : {}) }
}

// 내 정보 지우기: 이름·생년월일, 통화에서 알아낸 정보, 동의 날짜를 함께 지운다.
export function clearProfile() {
  try {
    localStorage.removeItem(PROFILE_KEY)
    localStorage.removeItem(COLLECTED_PDA_KEY)
    localStorage.removeItem(PROFILE_CONSENT_KEY)
    // v1 동의 날짜도 남기지 않는다.
    localStorage.removeItem('vpt.v1.profileConsentAt')
  } catch {
    // 저장 공간이 막힌 환경에서는 지울 것도 없다.
  }
}
