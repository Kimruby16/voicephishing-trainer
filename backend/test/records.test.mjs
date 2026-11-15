import assert from 'node:assert/strict'
import { once } from 'node:events'
import { randomUUID } from 'node:crypto'
import { mkdtemp, readFile, rm, readdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { test } from 'node:test'
import { buildRecord, CALLER, SCENARIO, writeJson } from '../src/record-store.mjs'
import { createTokenServer } from '../src/server.mjs'

const start = Date.parse('2026-11-14T16:00:00.000Z') // Nov 15 in Korea.
const client = { appVersion: '1.0', buildType: 'dev', platform: 'android' }
const session = { trainingId: randomUUID(), userId: randomUUID(), client, scenario: SCENARIO }
const caller = { ...CALLER, joinedAtMs: 0 }
const source = (turns = []) => ({ startedAtUnixMs: start, callers: [caller], turns, issues: [] })
const finish = (overrides = {}) => ({ endedAtUnixMs: start + 10_000, endReason: 'trainee_hangup',
  buttonPressEvents: [], clockUncertaintyMs: 20, ...overrides })

test('merges actual speaker transcripts by time, preserves overlap/text, and never assigns RF or confidence', () => {
  const input = source([
    { speaker: 'trainee', startMs: 2000, endMs: 4500, text: '  확인하고 다시 전화하겠습니다. ' },
    { speaker: 'C1', startMs: 1000, endMs: 3000, text: '다른 사람에게 알리지 마세요.' },
    { speaker: 'C1', startMs: 6000, endMs: 7000, text: '지금 확인하세요.' },
  ])
  const original = structuredClone(input)
  const result = buildRecord(session, input, finish({ buttonPressEvents: [
    { eventId: 'P1', pressedAtUnixMs: start + 2500 }, { eventId: 'P2', pressedAtUnixMs: start + 6500 },
  ] }))
  assert.equal(result.schemaVersion, 3)
  assert.deepEqual(result.turns.map((turn) => turn.speaker), ['C1', 'trainee', 'C1'])
  assert.deepEqual(result.turns.map((turn) => turn.seq), [1, 2, 3])
  assert.equal(result.turns[1].startMs, 2000)
  assert.equal(result.turns[1].text, input.turns[0].text)
  assert.ok(result.turns[1].startMs < result.turns[0].endMs)
  assert.deepEqual(result.buttonPressEvents, [{ eventId: 'P1', pressedAtMs: 2500 }, { eventId: 'P2', pressedAtMs: 6500 }])
  assert.deepEqual(result.redFlagEvents, [])
  assert.equal(result.capture.status, 'complete')
  assert.equal(result.call.localDate, '2026-11-15')
  assert.equal(result.turns.some((turn) => 'confidence' in turn), false)
  assert.deepEqual(input, original)
})

test('converter preserves explicit multiple callers without inferring a role switch from dialogue', () => {
  const input = source([
    { speaker: 'C2', startMs: 5000, endMs: 6000, text: '두 번째 역할의 실제 발언' },
    { speaker: 'C1', startMs: 0, endMs: 1000, text: '검사에게 연결합니다.' },
  ])
  input.callers.push({ ...caller, callerId: 'C2', persona: '검사', joinedAtMs: 5000 })
  const result = buildRecord(session, input, finish())
  assert.deepEqual(result.turns.map((turn) => turn.speaker), ['C1', 'C2'])
  assert.equal(result.callers[1].joinedAtMs, 5000)
  const one = buildRecord(session, source([input.turns[1]]), finish())
  assert.equal(one.callers.length, 1)
})

for (const endReason of ['completed', 'trainee_hangup', 'interrupted', 'error']) {
  test(`preserves ${endReason}, an empty trainee transcript, and no button presses`, () => {
    const result = buildRecord(session, source([{ speaker: 'C1', startMs: 0, endMs: 500, text: '안녕하세요.' }]), finish({ endReason }))
    assert.equal(result.call.endReason, endReason)
    assert.deepEqual(result.buttonPressEvents, [])
    assert.deepEqual(result.redFlagEvents, [])
    assert.equal(result.turns.some((turn) => turn.speaker === 'trainee'), false)
  })
}

test('missing timing is diagnosed, missing text stays null, and Whisper failure is never marked complete', () => {
  const input = source([
    { speaker: 'C1', startMs: 0, endMs: 500, text: null },
    { speaker: 'trainee', startMs: undefined, endMs: 3000, text: '시각 누락' },
  ])
  input.issues = ['whisper_transcription_failed']
  const result = buildRecord(session, input, finish())
  assert.equal(result.capture.status, 'partial')
  assert.ok(result.capture.issues.includes('whisper_transcription_failed'))
  assert.ok(result.capture.issues.includes('turn_missing_text_or_timing'))
  assert.equal(result.turns.length, 1)
  assert.equal(result.turns[0].text, null)
})

test('a null transcript is partial even when the upstream forgot to flag it', () => {
  const result = buildRecord(session, source([{ speaker: 'C1', startMs: 0, endMs: 500, text: null }]), finish())
  assert.equal(result.capture.status, 'partial')
})

async function serverFor(t, options = {}) {
  const root = await mkdtemp(join(tmpdir(), 'vpt-record-tests-'))
  const env = { LIVEKIT_URL: 'wss://test.livekit.cloud', LIVEKIT_API_KEY: 'test-key',
    LIVEKIT_API_SECRET: 'test-secret-with-at-least-32-characters', TRAINING_DATA_DIR: root, ...options }
  const server = createTokenServer(env)
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(async () => {
    await new Promise((done) => { server.close(done); server.closeAllConnections() })
    // Delete only the verified temporary directory this test created.
    assert.equal(dirname(resolve(root)), resolve(tmpdir()))
    assert.ok(basename(root).startsWith('vpt-record-tests-'))
    await rm(root, { recursive: true, force: true })
  })
  const base = `http://127.0.0.1:${server.address().port}`
  const response = await fetch(`${base}/api/livekit/token`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scenarioId: SCENARIO.scenarioId, userId: session.userId, client }) })
  assert.equal(response.status, 200)
  const { recording } = await response.json()
  const request = (suffix = '', body, token = recording.recordToken) => fetch(`${base}/api/training/${recording.trainingId}${suffix}`, {
    method: body === undefined ? 'GET' : 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  return { root, base, recording, request }
}
async function untilStatus(request, expected) {
  for (let attempt = 0; attempt < 100; attempt++) {
    const status = await (await request()).json()
    if (expected.includes(status.status)) return status
    await delay(20)
  }
  throw new Error('Record processing did not reach the expected state')
}

test('real HTTP finish persists a v3 JSON file, isolates access, accepts identical retries and rejects rewrites', async (t) => {
  const { root, recording, request } = await serverFor(t)
  const origin = Date.now() - 3000
  const input = source([{ speaker: 'C1', startMs: 0, endMs: 500, text: '서버 저장 테스트' },
    { speaker: 'trainee', startMs: 600, endMs: 900, text: '공식 번호로 확인하겠습니다.' }])
  input.startedAtUnixMs = origin
  const directory = join(root, recording.trainingId)
  await writeJson(join(directory, 'agent.json'), input)
  // Recorded provider outputs are a fixture here; HTTP handling and filesystem are real.
  await writeJson(join(directory, 'transcript.json'), input)
  const body = finish({ endedAtUnixMs: Date.now(), buttonPressEvents: [{ eventId: 'P1', pressedAtUnixMs: origin + 400 }] })
  assert.equal((await request()).status, 200)
  assert.equal((await request('', undefined, 'b'.repeat(64))).status, 404)
  const duplicates = await Promise.all([request('/finish', body), request('/finish', body)])
  assert.deepEqual(duplicates.map((response) => response.status), [202, 202])
  const saved = await untilStatus(request, ['saved', 'partial', 'error'])
  assert.equal(saved.status, 'saved')
  const disk = JSON.parse(await readFile(join(directory, 'record.json'), 'utf8'))
  assert.deepEqual(saved.record, disk)
  assert.equal(disk.trainingId, recording.trainingId)
  assert.equal(disk.userId, session.userId)
  assert.deepEqual(disk.buttonPressEvents, [{ eventId: 'P1', pressedAtMs: 400 }])
  assert.deepEqual(disk.redFlagEvents, [])
  assert.equal(JSON.stringify(disk).includes(recording.recordToken), false)
  assert.equal((await request('/finish', body)).status, 202)
  assert.equal((await request('/finish', { ...body, endReason: 'completed' })).status, 400)
  assert.deepEqual(JSON.parse(await readFile(join(directory, 'record.json'), 'utf8')), disk)
  assert.equal((await readdir(directory)).some((name) => name.endsWith('.tmp')), false)
})

test('HTTP rejects duplicate IDs, non-finite clocks, and future presses before starting a worker', async (t) => {
  const { request } = await serverFor(t)
  const now = Date.now()
  const event = { eventId: 'P1', pressedAtUnixMs: now }
  const body = finish({ endedAtUnixMs: now, buttonPressEvents: [event, event] })
  assert.equal((await request('/finish', body)).status, 400)
  assert.equal((await request('/finish', { ...body, buttonPressEvents: [{ ...event, pressedAtUnixMs: now + 1 }] })).status, 400)
  assert.equal((await request('/finish', { ...body, buttonPressEvents: [], clockUncertaintyMs: null })).status, 400)
  assert.equal((await (await request()).json()).status, 'recording')
})

test('a missing Python executable becomes an explicit processing error and retry clears stale errors', async (t) => {
  const { root, recording, request } = await serverFor(t, { WHISPER_PYTHON: join(tmpdir(), 'vpt-missing-python.exe') })
  await writeJson(join(root, recording.trainingId, 'agent.json'), { ...source(), startedAtUnixMs: Date.now() - 500 })
  assert.equal((await request('/finish', finish({ endedAtUnixMs: Date.now() }))).status, 202)
  assert.equal((await untilStatus(request, ['error'])).code, 'record_processing_failed')
  await writeJson(join(root, recording.trainingId, 'transcript.json'), { ...source(), startedAtUnixMs: Date.now() - 1000 })
  assert.equal((await request('/retry', {})).status, 202)
  assert.equal((await untilStatus(request, ['saved', 'error'])).status, 'saved')
})
