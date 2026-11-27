import { isDevMode } from './devMode.ts'
import { isNative } from './native.ts'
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

// 기록 준비 응답(토큰 응답의 recording과 같은 모양). 기록·연결 API에 Bearer로 쓴다.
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
  capture?: { startedAtUnixMs: number; turns: CaptureTurn[] }
}

export type RecordStatus = {
  status: 'recording' | 'processing' | 'saved' | 'partial' | 'error'
  record?: TrainingRecord | null
  error?: string | null
  code?: string | null
}

export type ConnectionStatus = {
  status: 'connecting' | 'connected' | 'reconnecting' | 'retry_exhausted' | 'unavailable' | 'ended'
  endReason?: EndReason | null
  attempt: number
  retryMode: 'automatic' | 'manual'
  maxAttempts: 1 | 3
  outageId: string | null
  canRetry: boolean
  code: string | null
  failureSource: 'gemini_connection' | 'agent' | null
  retryTarget: 'gemini' | null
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

// 다음 "아무때나 전화"의 시나리오 (FCM 대신 앱이 예약할 때 서버에 묻는다)
// scenarioId는 받기 버튼에서 토큰 요청에 보내고, 번호는 수신 화면에 띄운다.
// 모르는 번호로 오는 전화라 이름은 없다. 화면의 이름 자리에 번호가 뜬다.
export type NextScenario = {
  scenarioId: string
  callerNumber: string
}

// 서버가 꺼져 있거나 닿지 않을 때 오래 붙잡혀 있지 않도록 5초에서 끊는다.
export const getNextScenario = () =>
  request<NextScenario>('/api/scenarios/next', { signal: AbortSignal.timeout(5000) })

// 수신 화면이 떠 있는 동안 기록만 미리 만든다. 방·에이전트는 받기 뒤 requestToken에서 만든다.
// scenarioId: 이 통화에 쓸 시나리오. agent가 이 ID로 instruction을 고른다.
export const prepareTraining = (scenarioId: string) =>
  request<RecordingAccess>('/api/training', {
    method: 'POST',
    body: JSON.stringify({
      scenarioId,
      client: { appVersion: APP_VERSION, buildType: isDevMode() ? 'dev' : 'release', platform: isNative ? 'android' : 'web' },
    }),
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

export const getTraining = (access: RecordingAccess) => request<RecordStatus>(trainingPath(access), {}, access)

// 기록 저장·평가 실패 후 재시도 (JSON 생성 재시도. 통화 재연결과 다르다)
export const retryTraining = (access: RecordingAccess) =>
  request<RecordStatus>(`${trainingPath(access)}/retry`, { method: 'POST' }, access)

export const getConnection = (access: RecordingAccess) =>
  request<ConnectionStatus>(`${trainingPath(access)}/connection`, { signal: AbortSignal.timeout(3000) }, access)

// 자동 재연결 실패 후 사용자가 고른 재연결. 202는 접수일 뿐 성공이 아니다.
export const retryConnection = (access: RecordingAccess, outageId: string, requestId: string) =>
  request<{ status: 'accepted'; requestId: string }>(
    `${trainingPath(access)}/connection/retry`,
    { method: 'POST', body: JSON.stringify({ requestId, outageId }) },
    access,
  )
