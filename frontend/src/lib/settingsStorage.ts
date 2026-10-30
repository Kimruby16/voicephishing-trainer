const RANDOM_CALL_KEY = 'vpt.v1.randomCall'
const TUTORIAL_DONE_KEY = 'vpt.v1.tutorialDone'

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
