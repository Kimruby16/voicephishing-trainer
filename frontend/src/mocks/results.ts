import type { TrainingResult } from '../types/training.ts'

// 오답노트 초기 데이터 (Figma 오답노트 화면과 같은 내용). 저장된 결과가 없을 때 보여준다.
export const initialResults: TrainingResult[] = [
  {
    id: 'initial-3',
    scenarioId: 'scenario-prosecutor-01',
    foundRedFlags: ['RF01', 'RF03'],
    missedRedFlags: ['RF02', 'RF04'],
    score: 50,
    startedAt: '2026-10-01T10:00:00+09:00',
    endedAt: '2026-10-01T10:01:00+09:00',
  },
  {
    id: 'initial-2',
    scenarioId: 'scenario-prosecutor-01',
    foundRedFlags: ['RF01', 'RF02', 'RF03'],
    missedRedFlags: ['RF04'],
    score: 75,
    startedAt: '2026-09-24T10:00:00+09:00',
    endedAt: '2026-09-24T10:01:00+09:00',
  },
  {
    id: 'initial-1',
    scenarioId: 'scenario-prosecutor-01',
    foundRedFlags: [],
    missedRedFlags: ['RF01', 'RF02', 'RF03', 'RF04'],
    score: 0,
    startedAt: '2026-09-19T10:00:00+09:00',
    endedAt: '2026-09-19T10:01:00+09:00',
  },
]
