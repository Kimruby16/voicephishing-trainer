import { initialResults } from '../mocks/results.ts'
import type { TrainingResult } from '../types/training.ts'

const RESULTS_KEY = 'vpt.v1.results'

// 최신순. 아직 저장한 적이 없으면 오답노트 초기 데이터를 돌려준다.
export function loadResults(): TrainingResult[] {
  try {
    const raw = localStorage.getItem(RESULTS_KEY)
    if (!raw) return initialResults
    // 점수가 생기기 전에 저장된 결과는 임시 점수(찾은 비율)로 채운다.
    return (JSON.parse(raw) as TrainingResult[]).map((result) => {
      const total = result.foundRedFlags.length + result.missedRedFlags.length
      return { ...result, score: result.score ?? Math.round((result.foundRedFlags.length / total) * 100) }
    })
  } catch {
    return initialResults
  }
}

export function saveResult(result: TrainingResult) {
  try {
    localStorage.setItem(RESULTS_KEY, JSON.stringify([result, ...loadResults()]))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}
