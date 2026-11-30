import assert from 'node:assert/strict'
import { test } from 'node:test'
import { canRetryEvaluation, isEvaluating } from '../src/lib/trainingResult.ts'
import type { EvaluationStatus, TrainingRecord } from '../src/types/record.ts'

function recordWithEvaluation(status: EvaluationStatus, behaviorStatus?: EvaluationStatus): TrainingRecord {
  return {
    evaluation: { status, responseBehavior: behaviorStatus ? { status: behaviorStatus } : null },
  } as TrainingRecord
}

test('평가 설정을 고친 뒤 저장된 평가를 다시 요청할 수 있다', () => {
  assert.equal(canRetryEvaluation(recordWithEvaluation('not_configured')), true)
  assert.equal(canRetryEvaluation(recordWithEvaluation('complete', 'not_configured')), true)
  assert.equal(canRetryEvaluation(recordWithEvaluation('input_incomplete')), false)
})

test('위험 신호 평가가 실패하면 이전 대응행동 평가의 대기 상태에서 벗어난다', () => {
  assert.equal(isEvaluating(recordWithEvaluation('error', 'not_started')), false)
  assert.equal(canRetryEvaluation(recordWithEvaluation('error', 'not_started')), true)
  assert.equal(isEvaluating(recordWithEvaluation('complete', 'not_started')), true)
})
