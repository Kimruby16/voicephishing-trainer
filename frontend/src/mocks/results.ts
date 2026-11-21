import { toResult } from '../lib/trainingResult.ts'
import type { TrainingResult } from '../types/training.ts'
import { devRecords } from './devRecords.ts'

// 오답노트 초기 데이터. 저장된 결과가 없을 때 보여준다.
// 개발자 화면 목데이터(devRecords)와 같은 기록에서 만들어서 두 화면의 내용이 맞는다.
export const initialResults: TrainingResult[] = ['initial-3', 'initial-2', 'initial-1'].map((id) =>
  toResult(id, devRecords[id]),
)
