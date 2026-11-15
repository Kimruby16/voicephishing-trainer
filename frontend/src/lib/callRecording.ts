import { getClientInfo } from './native.ts'
import packageInfo from '../../package.json'

export type EndReason = 'completed' | 'trainee_hangup' | 'interrupted' | 'error'
export type RecordStatus = { status: 'idle' | 'recording' | 'processing' | 'saved' | 'partial' | 'error';
  fileName?: string; record?: Record<string, unknown>; error?: string }
type ButtonEvent = { eventId: string; pressedAtUnixMs: number }
type Finish = { endReason: EndReason; endedAtUnixMs: number; buttonPressEvents: ButtonEvent[]; clockUncertaintyMs: number }
type Pending = { trainingId: string; recordToken: string; serverOffsetMs: number; clockUncertaintyMs: number;
  lastActivityUnixMs: number; buttonPressEvents: ButtonEvent[]; finish?: Finish }
const KEY = 'vpt.v3.pending-recordings'
const USER_KEY = 'vpt.v3.anonymous-user'
const api = () => (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
const pending = (): Pending[] => {
  try { return JSON.parse(localStorage.getItem(KEY) || '[]') } catch { return [] }
}
function persist(value: Pending) {
  const entries = pending().filter((entry) => entry.trainingId !== value.trainingId)
  localStorage.setItem(KEY, JSON.stringify([...entries, value]))
}
function forget(id: string) { localStorage.setItem(KEY, JSON.stringify(pending().filter((entry) => entry.trainingId !== id))) }

export async function recordingIdentity() {
  let userId = localStorage.getItem(USER_KEY)
  if (!userId) { userId = crypto.randomUUID(); localStorage.setItem(USER_KEY, userId) }
  const native = await getClientInfo()
  return { userId, client: native ?? { appVersion: packageInfo.version,
    buildType: import.meta.env.PROD ? 'release' : 'dev', platform: 'web' } }
}

export class CallRecording {
  private value: Pending
  private notify: (status: RecordStatus) => void
  private polling = false
  private alive = true
  private heartbeat?: ReturnType<typeof setInterval>
  private timer?: ReturnType<typeof setTimeout>
  private lastStatus: RecordStatus = { status: 'recording' }
  constructor(value: Pending, notify: (status: RecordStatus) => void) {
    this.value = value
    this.notify = notify
    this.save()
  }
  static begin(data: { trainingId: string; recordToken: string; serverTimeUnixMs: number }, requestAt: number,
    responseAt: number, notify: (status: RecordStatus) => void) {
    if (!data || typeof data.trainingId !== 'string' || typeof data.recordToken !== 'string' || !Number.isFinite(data.serverTimeUnixMs)) {
      throw new Error('통화 기록 서버 응답이 올바르지 않습니다.')
    }
    const record = new CallRecording({ trainingId: data.trainingId, recordToken: data.recordToken,
      serverOffsetMs: data.serverTimeUnixMs - (requestAt + responseAt) / 2,
      clockUncertaintyMs: Math.ceil((responseAt - requestAt) / 2), lastActivityUnixMs: data.serverTimeUnixMs, buttonPressEvents: [] }, notify)
    record.heartbeat = setInterval(() => {
      record.value.lastActivityUnixMs = record.now()
      record.save()
    }, 5000)
    record.update({ status: 'recording' })
    return record
  }
  private now() { return Math.round(Date.now() + this.value.serverOffsetMs) }
  private update(status: RecordStatus) { this.lastStatus = status; if (this.alive) this.notify(status) }
  private save() {
    try { persist(this.value) } catch { this.update({ status: 'error', error: '기기에 임시 기록을 저장하지 못했습니다. 이 화면에서 서버 저장 완료를 확인해 주세요.' }) }
  }
  mark(pressedAtDeviceUnixMs = Date.now()) {
    if (this.value.finish) return
    this.value.buttonPressEvents.push({ eventId: `P${this.value.buttonPressEvents.length + 1}`,
      pressedAtUnixMs: Math.round(pressedAtDeviceUnixMs + this.value.serverOffsetMs) })
    this.value.lastActivityUnixMs = this.now()
    this.save()
  }
  finish(endReason: EndReason) {
    clearInterval(this.heartbeat)
    if (this.value.finish) return
    this.value.finish = { endReason, endedAtUnixMs: this.now(), buttonPressEvents: [...this.value.buttonPressEvents],
      clockUncertaintyMs: this.value.clockUncertaintyMs }
    this.save()
    void this.submit()
  }
  private async request(action = '', method = 'GET', body?: unknown) {
    const response = await fetch(`${api()}/api/training/${this.value.trainingId}${action}`, {
      method, headers: { Authorization: `Bearer ${this.value.recordToken}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(15_000), keepalive: method === 'POST',
    })
    const data = await response.json().catch(() => null)
    if (!response.ok) throw new Error(typeof data?.error === 'string' ? data.error : '통화 기록을 저장하지 못했습니다.')
    if (!['recording', 'processing', 'saved', 'partial', 'error'].includes(data?.status) ||
      (['saved', 'partial'].includes(data?.status) && data?.record?.schemaVersion !== 3)) {
      throw new Error('통화 기록 서버 응답이 올바르지 않습니다. 다시 시도해 주세요.')
    }
    return data as RecordStatus
  }
  private async submit() {
    if (!this.value.finish || this.polling) return
    this.polling = true
    this.update({ status: 'processing' })
    try {
      await this.request('/finish', 'POST', this.value.finish)
      this.poll(Date.now() + 16 * 60_000)
    } catch (error) {
      this.polling = false
      this.update({ status: 'error', error: error instanceof Error ? error.message : '기록 저장 실패' })
    }
  }
  private poll(deadline: number) {
    if (!this.alive) { this.polling = false; return }
    this.timer = setTimeout(() => { void (async () => {
      try {
        const status = await this.request()
        this.update(status)
        if (status.status === 'saved' || status.status === 'partial') {
          this.polling = false
          try { forget(this.value.trainingId) } catch { /* The server file is already durable. */ }
        } else if (status.status === 'error') this.polling = false
        else if (Date.now() > deadline) {
          this.polling = false
          this.update({ status: 'error', error: '전사 처리 시간이 길어지고 있습니다. 잠시 후 다시 확인해 주세요.' })
        } else this.poll(deadline)
      } catch (error) {
        this.polling = false
        this.update({ status: 'error', error: error instanceof Error ? error.message : '기록 조회 실패' })
      }
    })() }, 1500)
  }
  async retry() {
    if (!this.value.finish || this.polling) return
    try { await this.request('/retry', 'POST'); await this.submit() }
    catch (error) { this.update({ status: 'error', error: error instanceof Error ? error.message : '기록 재시도 실패' }) }
  }
  dispose() { this.alive = false; clearInterval(this.heartbeat); clearTimeout(this.timer) }
  get status() { return this.lastStatus }
}

// Restore interrupted/failed uploads on the next training page visit. The last
// heartbeat is evidence of an active call; a later page visit is not its end time.
export function restoreRecordings(): CallRecording[] {
  return pending().map((entry) => {
    entry.finish ??= { endReason: 'interrupted', endedAtUnixMs: entry.lastActivityUnixMs,
      buttonPressEvents: entry.buttonPressEvents, clockUncertaintyMs: entry.clockUncertaintyMs + 5000 }
    const record = new CallRecording(entry, () => {})
    void record.retry()
    return record
  })
}
