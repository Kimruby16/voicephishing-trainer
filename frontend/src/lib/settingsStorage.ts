const RANDOM_CALL_KEY = 'vpt.v1.randomCall'
const TUTORIAL_DONE_KEY = 'vpt.v1.tutorialDone'
const AGE_CONFIRMED_KEY = 'vpt.v1.ageConfirmed'
const PROFILE_CONSENT_KEY = 'vpt.v1.profileConsentAt'
const PROFILE_KEY = 'vpt.v1.profile'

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

// 내 정보 지우기: 이름·생년월일과 동의 날짜를 함께 지운다.
export function clearProfile() {
  try {
    localStorage.removeItem(PROFILE_KEY)
    localStorage.removeItem(PROFILE_CONSENT_KEY)
  } catch {
    // 저장 공간이 막힌 환경에서는 지울 것도 없다.
  }
}
