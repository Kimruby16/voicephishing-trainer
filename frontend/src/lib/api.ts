import { isDevMode } from './devMode.ts'
import { isNative } from './native.ts'
import { scenarioRequest, type Profile } from './settingsStorage.ts'
import type { EndReason, TrainingRecord } from '../types/record.ts'

// 백엔드(backend/server.py) 호출 모음. 요청·응답 원본 정의: backend/models.py
// 주소를 바꾸려면 frontend/.env.local에 VITE_API_URL을 넣는다.
const API_URL = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:3001'
const APP_VERSION = '0.0.0'

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

// 기록 준비 응답(토큰 응답의 recording과 같은 모양). 기록 API에 Bearer로 쓴다.
export type RecordingAccess = {
  trainingId: string
  recordToken: string
  serverTimeUnixMs: number
}

export type TokenResponse = {
  serverUrl: string
  participantToken: string
  roomName: string
  participantIdentity: string
  recording: RecordingAccess
}

// 기기 시계와 서버 시계 차이. 토큰 요청 왕복으로 추정한다.
export type ServerClock = {
  offsetMs: number
  uncertaintyMs: number
}

export type ButtonPress = { eventId: string; pressedAtUnixMs: number }

export type CaptureTurn = {
  speaker: 'C1' | 'trainee'
  text: string | null
  startMs: number | null
  endMs: number | null
}

export type FinishBody = {
  endReason: EndReason
  endedAtUnixMs: number
  buttonPressEvents: ButtonPress[]
  clockUncertaintyMs: number
  // collectedPda: 통화 중 상대방이 받아 낸 PDA 코드(값은 보내지 않는다). 하나도 없으면 생략한다.
  capture?: { startedAtUnixMs: number; turns: CaptureTurn[]; collectedPda?: string[] }
}

export type RecordStatus = {
  status: 'recording' | 'processing' | 'saved' | 'partial' | 'error'
  record?: TrainingRecord | null
  error?: string | null
  code?: string | null
}

async function request<T>(path: string, init: RequestInit = {}, access?: RecordingAccess): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body) headers.set('Content-Type', 'application/json')
  if (access) headers.set('Authorization', `Bearer ${access.recordToken}`)
  const response = await fetch(`${API_URL}${path}`, { ...init, headers })
  const data = await response.json().catch(() => null)
  if (!response.ok) throw new ApiError(response.status, data?.error ?? `요청 실패 (${response.status})`)
  return data as T
}

const trainingPath = (access: RecordingAccess) => `/api/training/${access.trainingId}`

// 다음 훈련 전화의 시나리오 (FCM 대신 앱이 예약할 때·홈 화면이 열릴 때 서버에 묻는다)
// 동의했으면 나이대와 이미 아는 항목의 코드를 보내 이 이용자에 맞춘 시나리오를 받는다. 서버는 ID를 바로 주고 뒤에서 만든다.
// scenarioId는 수신 화면에서 기록 준비 요청에 보내고, 번호는 수신 화면에 띄운다.
// 모르는 번호로 오는 전화라 이름은 없다. 화면의 이름 자리에 번호가 뜬다.
export type NextScenario = {
  scenarioId: string
  callerNumber: string
}

// 서버가 꺼져 있거나 닿지 않을 때 오래 붙잡혀 있지 않도록 5초에서 끊는다.
export const getNextScenario = () =>
  request<NextScenario>('/api/scenarios/next', {
    method: 'POST', body: JSON.stringify(scenarioRequest()), signal: AbortSignal.timeout(5000),
  })

// 수신 화면이 떠 있는 동안 기록만 미리 만든다. 방·에이전트는 받기 뒤 requestToken에서 만든다.
// 서버는 scenarioId로 시나리오를 찾아 my-agent에 넘길 값을 만든다.
// profile: 동의하고 입력한 이름·생년월일. 있으면 서버가 통화 지시문에 넣는다.
// knownPda: 동의한 휴대폰에 쌓인 지난 통화의 수집 정보. 서버는 지시문의 자리표시자({PDA-006})를 채울 때만 쓴다.
// 시나리오가 아직 만들어지는 중이면 서버가 8초까지 기다렸다 답한다.
export const prepareTraining = (scenarioId: string, profile: Profile | null, knownPda: Record<string, string>) =>
  request<RecordingAccess>('/api/training', {
    method: 'POST',
    body: JSON.stringify({
      scenarioId,
      client: { appVersion: APP_VERSION, buildType: isDevMode() ? 'dev' : 'release', platform: isNative ? 'android' : 'web' },
      ...(profile ? { profile } : {}),
      ...(Object.keys(knownPda).length > 0 ? { knownPda } : {}),
    }),
    // 울리는 동안 보낸 요청이 멈추면 받기가 계속 기다리지 않고 다시 요청하게 끊는다.
    signal: AbortSignal.timeout(10000),
  })

// 받기 뒤: 준비한 기록으로 방을 만들고 에이전트를 부른 뒤 토큰을 받는다.
export async function requestToken(access: RecordingAccess) {
  const startedAt = Date.now()
  const token = await request<TokenResponse>(`${trainingPath(access)}/token`, { method: 'POST' }, access)
  const receivedAt = Date.now()
  const clock: ServerClock = {
    offsetMs: token.recording.serverTimeUnixMs - (startedAt + receivedAt) / 2,
    uncertaintyMs: Math.min(60000, (receivedAt - startedAt) / 2),
  }
  return { token, clock }
}

// 받지 않은 전화의 준비한 기록을 지운다 (204).
export const cancelTraining = (access: RecordingAccess) =>
  request<null>(`${trainingPath(access)}/cancel`, { method: 'POST' }, access)

// 서버 시계 기준 지금 시각 (정수 ms)
export const serverNow = (clock: ServerClock) => Math.round(Date.now() + clock.offsetMs)

// 다시 보낼 때는 처음과 같은 본문이어야 한다 (다르면 400).
export const finishTraining = (access: RecordingAccess, body: FinishBody) =>
  request<RecordStatus>(`${trainingPath(access)}/finish`, {
    method: 'POST', body: JSON.stringify(body), signal: AbortSignal.timeout(10000),
  }, access)

export const getTraining = (access: RecordingAccess) =>
  request<RecordStatus>(trainingPath(access), { signal: AbortSignal.timeout(10000) }, access)

// 훈련 후 자세히 보기 (개발자 모드): 이 통화의 시나리오 파일과 my-agent에 넘긴 job metadata.
// 서버는 값이 채워진 지시문을 남기지 않아서, 준비 때 보낸 수집 정보(knownPda)를 다시 보내 같은 값을 만든다.
// 통화가 끝난 뒤(/finish 뒤)에만 준다.
export type TrainingScenario = {
  scenario: Record<string, unknown> & { persona: string; caseType: string; callerNumber: string }
  // 수집 정보가 준비 때와 달라 자리표시자를 채우지 못하면 null
  jobMetadata: {
    scenarioId: string
    trainingId: string
    prompts: { default_agent: { agent_instructions: string; greeting_instructions: string } } & Record<string, unknown>
    structured_output: unknown
  } | null
  // 요청한 시나리오 대신 기본 시나리오로 연결했으면 그 이유와 요청한 시나리오 파일
  fallbackReason: string | null
  requestedScenario: Record<string, unknown> | null
}

export const getTrainingScenario = (access: RecordingAccess, knownPda: Record<string, string>) =>
  request<TrainingScenario>(`${trainingPath(access)}/scenario`, {
    method: 'POST',
    body: JSON.stringify(Object.keys(knownPda).length > 0 ? { knownPda } : {}),
  }, access)

// 기록 저장·평가 실패 후 재시도
export const retryTraining = (access: RecordingAccess) =>
  request<RecordStatus>(`${trainingPath(access)}/retry`, { method: 'POST', signal: AbortSignal.timeout(10000) }, access)
