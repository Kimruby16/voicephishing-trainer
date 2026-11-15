import { createHash, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
import { mkdir, readFile, rename, unlink, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn } from 'node:child_process'

const BACKEND = resolve(dirname(fileURLToPath(import.meta.url)), '..')
export const RECORD_ROOT = resolve(process.env.TRAINING_DATA_DIR || join(BACKEND, 'data', 'training'))
export const SCENARIO = {
  scenarioId: 'scenario-prosecutor-01', scenarioVersion: 1, caseCategory: 'agency', caseType: 'prosecutor',
}
export const CALLER = {
  callerId: 'C1', persona: '가상의 수사기관 직원', displayName: '홍길동', displayNumber: '010-1234-5678',
}
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const END_REASONS = new Set(['completed', 'trainee_hangup', 'interrupted', 'error'])
const digest = (value) => createHash('sha256').update(value).digest()
const sleep = (ms) => new Promise((done) => { const timer = setTimeout(done, ms); timer.unref() })

export async function readJson(path) {
  try { return JSON.parse(await readFile(path, 'utf8')) } catch (error) { if (error.code === 'ENOENT') return null; throw error }
}
export async function writeJson(path, value) {
  await mkdir(dirname(path), { recursive: true })
  const temp = `${path}.${randomUUID()}.tmp`
  await writeFile(temp, JSON.stringify(value, null, 2), { mode: 0o600 })
  await rename(temp, path)
}

export function validateClient(body) {
  if (body.userId !== undefined && !UUID.test(body.userId)) throw new Error('익명 사용자 ID가 올바르지 않습니다.')
  const client = body.client
  if (client !== undefined && (!client || typeof client.appVersion !== 'string' || !client.appVersion.length || client.appVersion.length > 50 ||
    !['dev', 'release'].includes(client.buildType) || !['android', 'web'].includes(client.platform))) throw new Error('앱 버전 정보가 올바르지 않습니다.')
}

export function createRecordStore(env = process.env) {
  const root = resolve(env.TRAINING_DATA_DIR || RECORD_ROOT)
  const jobs = new Map()
  const finishLocks = new Map()
  const pathFor = (id, file) => { if (!UUID.test(id)) throw new Error('Invalid training ID'); return join(root, id, file) }
  const python = env.WHISPER_PYTHON || join(BACKEND, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')

  async function create(body) {
    validateClient(body)
    const trainingId = randomUUID()
    const recordToken = randomBytes(32).toString('hex')
    await writeJson(pathFor(trainingId, 'session.json'), {
      trainingId, userId: body.userId || randomUUID(), client: body.client || null,
      scenario: SCENARIO, caller: CALLER, tokenHash: digest(recordToken).toString('hex'), createdAtUnixMs: Date.now(),
    })
    return { trainingId, recordToken }
  }

  async function authorize(id, authorization) {
    if (!UUID.test(id) || !/^Bearer [a-f0-9]{64}$/.test(authorization || '')) return null
    const session = await readJson(pathFor(id, 'session.json'))
    if (!session || !timingSafeEqual(digest(authorization.slice(7)), Buffer.from(session.tokenHash, 'hex'))) return null
    return session
  }

  async function finishUnlocked(id, body, session) {
    if (!body || !END_REASONS.has(body.endReason) || !Number.isSafeInteger(body.endedAtUnixMs) ||
      body.endedAtUnixMs < session.createdAtUnixMs - 60_000 || body.endedAtUnixMs > Date.now() + 60_000 ||
      !Array.isArray(body.buttonPressEvents) || body.buttonPressEvents.length > 2000 ||
      !Number.isFinite(body.clockUncertaintyMs) || body.clockUncertaintyMs < 0 || body.clockUncertaintyMs > 60_000) throw new Error('통화 종료 기록이 올바르지 않습니다.')
    const ids = new Set()
    for (const event of body.buttonPressEvents) {
      if (!event || !/^P[1-9]\d{0,5}$/.test(event.eventId) || ids.has(event.eventId) || !Number.isSafeInteger(event.pressedAtUnixMs) ||
        event.pressedAtUnixMs < session.createdAtUnixMs - 60_000 || event.pressedAtUnixMs > body.endedAtUnixMs) throw new Error('버튼 입력 기록이 올바르지 않습니다.')
      ids.add(event.eventId)
    }
    const finishPath = pathFor(id, 'finish.json')
    const existing = await readJson(finishPath)
    // Retries use the exact same payload. A second, different finish must not rewrite a saved call.
    const normalized = { endReason: body.endReason, endedAtUnixMs: body.endedAtUnixMs,
      clockUncertaintyMs: body.clockUncertaintyMs,
      buttonPressEvents: body.buttonPressEvents.map(({ eventId, pressedAtUnixMs }) => ({ eventId, pressedAtUnixMs })) }
    if (existing && JSON.stringify(existing) !== JSON.stringify(normalized)) throw new Error('이미 다른 종료 기록이 저장되어 있습니다.')
    if (!existing) await writeJson(finishPath, normalized)
    startJob(id)
  }

  async function finish(id, body, session) {
    const previous = finishLocks.get(id) || Promise.resolve()
    const operation = previous.catch(() => {}).then(() => finishUnlocked(id, body, session))
    finishLocks.set(id, operation)
    try { await operation } finally { if (finishLocks.get(id) === operation) finishLocks.delete(id) }
  }

  function startJob(id) {
    if (jobs.has(id)) return
    const work = (async () => {
      if (await readJson(pathFor(id, 'record.json'))) return
      // The room closes before its agent has drained the last transcript/audio frames.
      for (let count = 0; count < 60; count++) {
        if (await readJson(pathFor(id, 'agent.json'))) break
        await sleep(1000)
      }
      if (!await readJson(pathFor(id, 'agent.json'))) {
        await writeJson(pathFor(id, 'error.json'), { code: 'agent_capture_missing', message: '음성 에이전트의 통화 기록이 아직 없습니다. 에이전트와 저장 경로를 확인하고 다시 시도해 주세요.' })
        return
      }
      if (!await readJson(pathFor(id, 'transcript.json'))) {
        await new Promise((done, reject) => {
          const child = spawn(python, [join(BACKEND, 'transcribe.py'), join(root, id)], {
            cwd: BACKEND, env: { ...process.env, ...env }, windowsHide: true, stdio: 'ignore',
          })
          const timer = setTimeout(() => { child.kill(); reject(new Error('whisper_timeout')) }, 15 * 60_000)
          child.on('error', (error) => { clearTimeout(timer); reject(error) })
          child.on('exit', (code) => { clearTimeout(timer); code === 0 ? done() : reject(new Error('whisper_failed')) })
        })
      }
      const [source, final, session] = await Promise.all([
        readJson(pathFor(id, 'transcript.json')), readJson(pathFor(id, 'finish.json')), readJson(pathFor(id, 'session.json')),
      ])
      const record = buildRecord(session, source, final)
      await writeJson(pathFor(id, 'record.json'), record)
    })().catch(async () => {
      await writeJson(pathFor(id, 'error.json'), { code: 'record_processing_failed', message: '전사·JSON 저장을 완료하지 못했습니다. Python과 Whisper 설치를 확인하고 다시 시도해 주세요.' }).catch(() => {})
    }).finally(() => jobs.delete(id))
    jobs.set(id, work)
  }

  async function status(id, retry = false) {
    const record = await readJson(pathFor(id, 'record.json'))
    if (record) return { status: record.capture.status === 'complete' ? 'saved' : 'partial', fileName: `${id}.json`, record }
    const error = await readJson(pathFor(id, 'error.json'))
    if (error && !retry) return { status: 'error', error: error.message, code: error.code }
    if (await readJson(pathFor(id, 'finish.json'))) {
      if (retry && error) await unlink(pathFor(id, 'error.json')).catch((error) => { if (error.code !== 'ENOENT') throw error })
      if (!error || retry) startJob(id)
      return { status: 'processing' }
    }
    return { status: 'recording' }
  }
  return { create, authorize, finish, status }
}

export function buildRecord(session, source, final) {
  if (!source || !Number.isFinite(source.startedAtUnixMs) || !final) throw new Error('Missing captured timestamps')
  const origin = source.startedAtUnixMs
  const duration = final.endedAtUnixMs - origin
  if (duration < 0) throw new Error('Invalid call clock')
  const issues = [...(source.issues || [])]
  if (!session.client) issues.push('client_metadata_missing')
  const callers = source.callers || []
  const callerIds = new Set(callers.map((caller) => caller.callerId))
  const turns = []
  for (const turn of source.turns || []) {
    if (!Number.isFinite(turn.startMs) || !Number.isFinite(turn.endMs) || turn.startMs < 0 || turn.endMs < turn.startMs ||
      (turn.speaker !== 'trainee' && !callerIds.has(turn.speaker)) || (turn.text !== null && typeof turn.text !== 'string')) {
      issues.push('turn_missing_text_or_timing'); continue
    }
    if (turn.endMs > duration + final.clockUncertaintyMs + 250) issues.push('turn_after_hangup')
    const { speaker, startMs, endMs, text } = turn
    if (text === null || !text.trim()) issues.push('turn_transcript_missing')
    turns.push({ speaker, startMs, endMs, text })
  }
  const buttonPressEvents = []
  for (const event of final.buttonPressEvents) {
    const pressedAtMs = Math.round(event.pressedAtUnixMs - origin)
    if (pressedAtMs < 0 || pressedAtMs > duration) { issues.push('button_outside_call'); continue }
    buttonPressEvents.push({ eventId: event.eventId, pressedAtMs })
  }
  turns.sort((a, b) => a.startMs - b.startMs || a.endMs - b.endMs)
  const startedAt = new Date(origin).toISOString()
  return {
    schemaVersion: 3, trainingId: session.trainingId, userId: session.userId, client: session.client,
    scenario: session.scenario, callers,
    call: { startedAt, endedAt: new Date(final.endedAtUnixMs).toISOString(),
      localDate: new Date(origin + 9 * 3600_000).toISOString().slice(0, 10), endReason: final.endReason },
    turns: turns.map((turn, index) => ({ seq: index + 1, ...turn })), buttonPressEvents, redFlagEvents: [],
    capture: { status: issues.length ? 'partial' : 'complete', issues: [...new Set(issues)],
      callerTranscript: 'gemini-live-output', traineeTranscript: 'faster-whisper',
      callerTiming: 'agent-playout', traineeTiming: 'received-audio-samples',
      buttonClockUncertaintyMs: final.clockUncertaintyMs, devicePlaybackVerified: false },
  }
}
