// 예방수칙 탭의 카드 내용 (mocks/scenario.ts). 서버 RF01~RF33과 번호 뜻이 다르다.
export type RedFlagId = 'RF01' | 'RF02' | 'RF03' | 'RF04'

export type RedFlag = {
  id: RedFlagId
  title: string
  quote: string
  why: string
  howTo: string
  // 결과 카드의 "기억할 것!": 평소에 기억할 원칙 (백엔드 요구의 '예방수칙')
  remember: string
}

export type Scenario = {
  id: string
  callerName: string
  callerNumber: string
  redFlags: RedFlag[]
}

// ended(통화 종료 화면) → analyzing(서버 평가 기다림) → result
export type TrainingPhase = 'incoming' | 'calling' | 'ended' | 'analyzing' | 'result' | 'paused'

// 진행 중 세션: 메모리에만 존재하고 저장하지 않는다.
export type TrainingSession = {
  scenarioId: string
  phase: TrainingPhase
  startedAt: string
}

// 서버가 찾은 수상한 말 하나 (redFlagEvents 하나). 같은 RF 코드가 여러 번 나올 수 있다.
export type ResultRedFlag = {
  eventId: string
  // 서버 RF 코드 RF01~RF33. 카드 문구는 lib/rfRules.ts의 rfGuides
  rfCode: string
  // AI가 실제로 한 말
  quote: string
  found: boolean
}

export type ResultStatus = 'scored' | 'no_targets' | 'no_behavior_targets' | 'unavailable'

// 완료된 결과: 서버 평가가 끝나면 localStorage에 저장한다.
export type TrainingResult = {
  // 서버 기록이 있으면 trainingId와 같다.
  id: string
  scenarioId: string
  status: ResultStatus
  redFlags: ResultRedFlag[]
  // 100점 만점 (evaluation.totalScore). 산정되지 않았으면 null
  score: number | null
  detectionScore?: number | null
  responseBehaviorScore?: number | null
  responseBehaviorCounts?: { successful: number; total: number } | null
  unavailableMessage?: string | null
  startedAt: string
  endedAt: string
}
