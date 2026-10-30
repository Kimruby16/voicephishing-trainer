const RANDOM_CALL_KEY = 'vpt.v1.randomCall'

// "아무때나 전화오기" 토글. 저장된 값이 없으면 꺼진 상태로 시작한다.
export function loadRandomCall(): boolean {
  try {
    return localStorage.getItem(RANDOM_CALL_KEY) === 'true'
  } catch {
    return false
  }
}

export function saveRandomCall(enabled: boolean) {
  try {
    localStorage.setItem(RANDOM_CALL_KEY, String(enabled))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}
