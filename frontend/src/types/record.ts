// 서버 통화 기록(schemaVersion 4)과 평가 결과. 개발자 화면에 쓰는 필드만 둔다.
// 원본 정의: backend/models.py

export type EndReason = 'completed' | 'trainee_hangup' | 'interrupted' | 'error'
export type EvaluationStatus = 'not_started' | 'processing' | 'complete' | 'input_incomplete' | 'not_configured' | 'error'
export type ScoreStatus = 'pending' | 'scored' | 'no_targets' | 'unavailable'

export type Turn = {
  seq: number
  // 발신자는 'C1', 사용자는 'trainee'
  speaker: string
  // 통화 시작 기준 ms. 확인하지 못한 시각은 null
  startMs: number | null
  endMs: number | null
  text: string | null
}

export type Evidence = {
  seq: number
  quote: string
}

export type RedFlagEvent = {
  eventId: string
  rfCode: string
  countAtSeq: number
  confirmedAtSeq: number
  evidence: Evidence[]
  // 같은 행동이 반복된 발화 번호 (처음 발화 포함)
  occurrenceSeqs: number[]
}

export type RecognitionEvent = {
  eventId: string
  source: 'button' | 'speech'
  atMs: number
  traineeSeq?: number | null
  quote?: string | null
  kind?: 'suspicion' | 'verification' | 'refusal' | null
  matchedSeq?: number | null
  matchedOccurrenceSeq?: number | null
  outcome: 'found' | 'duplicate' | 'false_positive'
}

// 인정 구간: 발화 시작 ~ 종료 후 10초
export type RecognitionWindow = {
  seq: number
  startMs: number
  endMs: number
  recognitionEndMs: number
  rfEventIds: string[]
}

export type SuspiciousSegment = {
  countAtSeq: number
  seqs: number[]
  rfEventIds: string[]
  found: boolean
  recognitionEventIds: string[]
  recognitionWindows: RecognitionWindow[]
}

export type RiskRequest = {
  requestIndex: number
  rfEventId: string
  rfCode: string
  raCode: string
  quote: string
  action: string
}

export type RefusalItem = {
  callerSeq: number
  rfCodes: string[]
  requiredActions: RiskRequest[]
  receiverSeq: number | null
  decision: 'success' | 'failure'
  evidence: Evidence[]
  reason: string
}

export type ExcludedRefusalItem = {
  callerSeq: number
  reasonCode: 'condition_not_met' | 'no_response'
  quote: string
  reason: string
}

export type ExplicitSuspicionResult = {
  status: EvaluationStatus
  code: string | null
  error: string | null
  found: boolean | null
  evidence: Evidence[]
  score: number | null
  maxScore: number
}

export type RefusalResult = {
  status: EvaluationStatus
  scoreStatus: ScoreStatus
  code: string | null
  error: string | null
  totalEligibleUtterances: number | null
  successfulUtterances: number | null
  score: number | null
  maxScore: number
  items: RefusalItem[]
  excludedItems: ExcludedRefusalItem[]
}

export type ResponseBehaviorEvaluation = {
  status: EvaluationStatus
  scoreStatus: ScoreStatus
  ruleVersion: string
  model: string | null
  code: string | null
  error: string | null
  latencyMs: number | null
  score: number | null
  maxScore: number
  suspicionExpression: ExplicitSuspicionResult
  refusalEvaluation: RefusalResult
}

export type Evaluation = {
  status: EvaluationStatus
  scoreStatus: ScoreStatus
  ruleVersion: string
  model: string | null
  code: string | null
  error: string | null
  latencyMs: number | null
  // RF 탐지 점수
  score: number | null
  maxScore: number
  responseBehaviorScore: number | null
  responseBehaviorCounts?: { successful: number; total: number } | null
  totalScore: number | null
  responseBehavior: ResponseBehaviorEvaluation | null
  totalSegments: number | null
  foundSegments: number | null
  missedSeqs: number[]
  falsePositiveCount: number | null
  segments: SuspiciousSegment[]
  recognitionEvents: RecognitionEvent[]
}

export type TrainingRecord = {
  schemaVersion: 4
  trainingId: string
  scenario: {
    scenarioId: string
    caseType: string
  }
  call: {
    startedAt: string
    endedAt: string
    endReason: EndReason
  }
  turns: Turn[]
  buttonPressEvents: { eventId: string; pressedAtMs: number }[]
  redFlagEvents: RedFlagEvent[]
  capture: {
    status: 'complete' | 'partial'
    issues: string[]
    buttonClockUncertaintyMs: number
  }
  evaluation: Evaluation | null
}
