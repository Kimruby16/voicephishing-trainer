import type { TrainingResult } from '../types/training.ts'

const RESULTS_KEY = 'vpt.v1.results'

export function loadResults(): TrainingResult[] {
  try {
    const raw = localStorage.getItem(RESULTS_KEY)
    return raw ? (JSON.parse(raw) as TrainingResult[]) : []
  } catch {
    return []
  }
}

export function saveResult(result: TrainingResult) {
  try {
    localStorage.setItem(RESULTS_KEY, JSON.stringify([result, ...loadResults()]))
  } catch {
    // 저장 공간이 막힌 환경에서는 저장 없이 진행한다.
  }
}
