import type { EvaluationStatus, TrainingRecord } from '../types/record.ts'
import type { TrainingResult } from '../types/training.ts'

const isPending = (status: EvaluationStatus) => status === 'not_started' || status === 'processing'

// RF 평가와 대응행동 평가 중 하나라도 아직 진행 중이면 true.
// input_incomplete·error·not_configured는 다시 바뀌지 않는 최종 상태라 기다리지 않는다.
export function isEvaluating(record: TrainingRecord) {
  const evaluation = record.evaluation
  if (!evaluation) return false
  if (isPending(evaluation.status)) return true
  return evaluation.responseBehavior != null && isPending(evaluation.responseBehavior.status)
}

// 일시 오류라 다시 평가하면 결과가 달라질 수 있는지. 기록 문제(input_incomplete)는 다시 해도 같다.
export function canRetryEvaluation(record: TrainingRecord) {
  const evaluation = record.evaluation
  return evaluation?.status === 'error' || evaluation?.responseBehavior?.status === 'error'
}

// 서버 기록을 결과 화면·오답노트용으로 바꾼다. 카드는 RF마다(redFlagEvents 하나 = 카드 하나).
export function toResult(id: string, record: TrainingRecord): TrainingResult {
  const evaluation = record.evaluation
  const redFlags = record.redFlagEvents.map((event) => {
    const segment = evaluation?.segments.find((item) => item.rfEventIds.includes(event.eventId))
    const quote = event.evidence.find((item) => item.seq === event.confirmedAtSeq) ?? event.evidence[0]
    return { eventId: event.eventId, rfCode: event.rfCode, quote: quote?.quote ?? '', found: segment?.found ?? false }
  })
  const status =
    evaluation?.totalScore != null
      ? 'scored'
      : evaluation?.status === 'complete' && evaluation.scoreStatus === 'no_targets'
        ? 'no_targets'
        : evaluation?.status === 'complete' && evaluation.responseBehaviorCounts?.total === 0
          ? 'no_behavior_targets'
          : 'unavailable'
  return {
    id,
    scenarioId: record.scenario.scenarioId,
    status,
    redFlags,
    score: evaluation?.totalScore ?? null,
    detectionScore: evaluation?.score ?? null,
    responseBehaviorScore: evaluation?.responseBehaviorScore ?? null,
    responseBehaviorCounts: evaluation?.responseBehaviorCounts ?? null,
    unavailableMessage: status === 'unavailable' ? evaluation?.error ?? evaluation?.responseBehavior?.error ?? null : null,
    startedAt: record.call.startedAt,
    endedAt: record.call.endedAt,
  }
}
