// Offline integration check. The WAV is synthetic and caller output is a fixture.
// No LiveKit/Gemini service, actual microphone, or scoring API is contacted.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { copyFile, readFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'
import { createTokenServer } from '../src/server.mjs'
import { CALLER, writeJson } from '../src/record-store.mjs'

const backend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const root = join(backend, 'data', 'validation')
const input = resolve(process.argv[2] || join(root, 'trainee-ko.wav'))
const python = join(backend, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
function pythonResult(code, args = []) {
  return new Promise((done, reject) => {
    const child = spawn(python, ['-c', code, ...args], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
    let output = ''
    child.stdout.on('data', (data) => { output += data })
    child.on('error', reject)
    child.on('exit', (code) => code === 0 ? done(output.trim()) : reject(new Error('Validation helper failed')))
  })
}
const audioDuration = Number(await pythonResult('import sys,wave; w=wave.open(sys.argv[1]); print(w.getnframes()/w.getframerate())', [input]))
assert.ok(audioDuration > 0 && audioDuration < 45, 'Use a short synthetic WAV for this validation')
const server = createTokenServer({ LIVEKIT_URL: 'wss://validation.invalid', LIVEKIT_API_KEY: 'validation-key',
  LIVEKIT_API_SECRET: 'local-validation-secret-not-a-real-key', TRAINING_DATA_DIR: root, WHISPER_PYTHON: python, WHISPER_MODEL: 'base' })
server.listen(0, '127.0.0.1')
await once(server, 'listening')
const base = `http://127.0.0.1:${server.address().port}`
try {
  const token = await fetch(`${base}/api/livekit/token`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scenarioId: 'scenario-prosecutor-01', userId: randomUUID(),
      client: { appVersion: 'validation-fixture', platform: 'web', buildType: 'dev' } }) })
  assert.equal(token.status, 200)
  const { recording } = await token.json()
  const directory = join(root, recording.trainingId)
  const origin = Date.now()
  await copyFile(input, join(directory, 'mic-1.wav'))
  await writeJson(join(directory, 'agent.json'), {
    startedAtUnixMs: origin, callers: [{ ...CALLER, joinedAtMs: 0 }], userSpeechDetected: true,
    issues: ['synthetic_validation_fixture'],
    turns: [{ speaker: 'C1', startMs: 0, endMs: 1000, text: '[자동 검증용 가상 발신자 발언] 통화 기록 저장을 확인합니다.' }],
    tracks: [{ file: 'mic-1.wav', startMs: 1000, samples: Math.round(audioDuration * 16000) }],
  })
  // Let the fixture timeline elapse, so even this synthetic finish uses a real end clock.
  await delay(Math.ceil(audioDuration * 1000) + 1200)
  const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${recording.recordToken}` }
  const finished = await fetch(`${base}/api/training/${recording.trainingId}/finish`, { method: 'POST', headers,
    body: JSON.stringify({ endReason: 'trainee_hangup', endedAtUnixMs: Date.now(), clockUncertaintyMs: 0,
      buttonPressEvents: [{ eventId: 'P1', pressedAtUnixMs: origin + 500 }, { eventId: 'P2', pressedAtUnixMs: origin + 1500 }] }) })
  assert.equal(finished.status, 202)
  let status
  for (let index = 0; index < 180; index++) {
    status = await (await fetch(`${base}/api/training/${recording.trainingId}`, { headers })).json()
    if (['saved', 'partial', 'error'].includes(status.status)) break
    await delay(500)
  }
  assert.equal(status.status, 'partial') // Deliberately labelled as synthetic, never a real completed call.
  assert.deepEqual(status.record.capture.issues, ['synthetic_validation_fixture'])
  const trainees = status.record.turns.filter((turn) => turn.speaker === 'trainee')
  assert.ok(trainees.length > 0, 'The real local Whisper worker must return Korean speech')
  assert.match(trainees.map((turn) => turn.text).join(' '), /전화|확인|보내/)
  assert.ok(trainees.every((turn) => turn.startMs >= 1000 && turn.endMs >= turn.startMs && !('confidence' in turn)))
  assert.deepEqual(status.record.redFlagEvents, [])
  assert.deepEqual(status.record.buttonPressEvents, [{ eventId: 'P1', pressedAtMs: 500 }, { eventId: 'P2', pressedAtMs: 1500 }])
  const recordPath = join(directory, 'record.json')
  assert.deepEqual(JSON.parse(await readFile(recordPath, 'utf8')), status.record)
  await writeJson(join(root, 'latest-result.json'), { fixture: 'synthetic Korean WAV + caller fixture',
    recordPath, trainingId: recording.trainingId, traineeTurns: trainees.length, passed: true,
    verified: ['local HTTP', 'real offline faster-whisper', 'speaker mapping', 'button offsets', 'durable JSON'],
    unverified: ['LiveKit/Gemini network', 'physical volume buttons', 'device playout delay'] })
  console.log(JSON.stringify({ passed: true, recordPath, traineeTurns: trainees.length }))
} finally {
  await new Promise((done) => { server.close(done); server.closeAllConnections() })
}
