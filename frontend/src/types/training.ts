export type RedFlagId = 'RF01' | 'RF02' | 'RF03' | 'RF04'

export type RedFlag = {
  id: RedFlagId
  title: string
  quote: string
  why: string
  howTo: string
  // 결과 카드의 "기억할 것!": 평소에 기억할 원칙 (백엔드 요구의 '예방수칙')
  remember: string
  // Mock 판정용: 통화 시작 후 이 시간대(초)에 A+D를 누르면 찾은 것으로 본다.
  startSec: number
  endSec: number
}

export type Scenario = {
  id: string
  callerName: string
  callerNumber: string
  // Mock 통화 길이(초). 이 시간이 지나면 상대가 전화를 끊는다.
  durationSec: number
  redFlags: RedFlag[]
}

export type TrainingPhase = 'incoming' | 'calling' | 'ended' | 'result' | 'paused'

// 진행 중 세션: 메모리에만 존재하고 저장하지 않는다.
export type TrainingSession = {
  scenarioId: string
  phase: TrainingPhase
  startedAt: string
  foundRedFlags: RedFlagId[]
}

// 완료된 결과: ended → result로 넘어갈 때 localStorage에 저장한다.
export type TrainingResult = {
  id: string
  scenarioId: string
  foundRedFlags: RedFlagId[]
  missedRedFlags: RedFlagId[]
  // 100점 만점. 백엔드 연결 후 evaluation.totalScore를 넣는다.
  score: number
  startedAt: string
  endedAt: string
}
