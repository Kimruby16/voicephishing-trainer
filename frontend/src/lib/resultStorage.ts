import { initialResults } from '../mocks/results.ts'
import type { TrainingResult } from '../types/training.ts'

const RESULTS_KEY = 'vpt.v1.results'

// 서버 연결 전 형식(foundRedFlags/missedRedFlags, 목 시나리오 RF01~04)으로 저장된 결과는 RF 뜻이 달라 보여줄 수 없다.
// 오답노트 초기 데이터(initial-*)는 새 형식으로 바꿔서 보여주고, 나머지 예전 결과는 뺀다.
const isCurrent = (result: TrainingResult) => Array.isArray(result.redFlags)

// 최신순. 아직 저장한 적이 없으면 오답노트 초기 데이터를 돌려준다.
export function loadResults(): TrainingResult[] {
  try {
    const raw = localStorage.getItem(RESULTS_KEY)
    if (!raw) return initialResults
    return (JSON.parse(raw) as TrainingResult[])
      .map((result) => (isCurrent(result) ? result : initialResults.find((initial) => initial.id === result.id)))
      .filter((result) => result !== undefined)
  } catch {
    return initialResults
  }
}

// 같은 id가 있으면 바꾼다 (평가 재시도로 결과가 바뀐 경우).
export function saveResult(result: TrainingResult) {
  try {
    const others = loadResults().filter((saved) => saved.id !== result.id)
    localStorage.setItem(RESULTS_KEY, JSON.stringify([result, ...others]))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}
