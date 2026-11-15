import assert from 'node:assert/strict'
import { once } from 'node:events'
import { test } from 'node:test'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { TokenVerifier } from 'livekit-server-sdk'
import { createTokenServer } from '../src/server.mjs'

const env = {
  LIVEKIT_URL: 'wss://test.livekit.cloud',
  LIVEKIT_API_KEY: 'test-key',
  LIVEKIT_API_SECRET: 'test-secret-with-at-least-32-characters',
  LIVEKIT_AGENT_NAME: 'test-training-agent',
  ALLOWED_ORIGINS: 'http://localhost:5173',
}

async function withServer(t, config = env) {
  const root = await mkdtemp(join(tmpdir(), 'vpt-token-tests-'))
  const server = createTokenServer({ ...config, TRAINING_DATA_DIR: root })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(async () => {
    await new Promise((done) => { server.close(done); server.closeAllConnections() })
    assert.equal(dirname(resolve(root)), resolve(tmpdir()))
    assert.ok(basename(root).startsWith('vpt-token-tests-'))
    await rm(root, { recursive: true, force: true })
  })
  const base = `http://127.0.0.1:${server.address().port}`
  return (body = { scenarioId: 'scenario-prosecutor-01' }, options = {}) => fetch(`${base}/api/livekit/token`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Origin: 'http://localhost:5173', ...options.headers },
    body: typeof body === 'string' ? body : JSON.stringify(body),
  })
}

test('issues a signed, short-lived microphone-only token with scenario dispatch and unique room', async (t) => {
  const request = await withServer(t)
  const response = await request()
  assert.equal(response.status, 200)
  assert.equal(response.headers.get('cache-control'), 'no-store')
  assert.equal(response.headers.get('access-control-allow-origin'), 'http://localhost:5173')
  const body = await response.json()
  assert.equal(body.serverUrl, env.LIVEKIT_URL)
  assert.equal(JSON.stringify(body).includes(env.LIVEKIT_API_SECRET), false)
  const claims = await new TokenVerifier(env.LIVEKIT_API_KEY, env.LIVEKIT_API_SECRET).verify(body.participantToken)
  assert.equal(claims.sub, body.participantIdentity)
  assert.equal(claims.video.room, body.roomName)
  assert.equal(claims.video.roomJoin, true)
  assert.equal(claims.video.canPublishData, false)
  assert.deepEqual(claims.video.canPublishSources, ['microphone'])
  assert.ok(claims.exp - claims.nbf <= 300)
  assert.equal(claims.roomConfig.agents[0].agentName, env.LIVEKIT_AGENT_NAME)
  assert.deepEqual(JSON.parse(claims.roomConfig.agents[0].metadata), {
    scenarioId: 'scenario-prosecutor-01', trainingId: body.recording.trainingId,
  })
  assert.match(body.recording.recordToken, /^[a-f0-9]{64}$/)
  assert.equal(typeof body.recording.serverTimeUnixMs, 'number')
  assert.notEqual((await (await request()).json()).roomName, body.roomName)
})

test('rejects untrusted origins and invalid/oversized payloads', async (t) => {
  const request = await withServer(t)
  const forbidden = await request(undefined, { headers: { Origin: 'https://untrusted.example' } })
  assert.equal(forbidden.status, 403)
  assert.equal(forbidden.headers.get('access-control-allow-origin'), null)
  assert.equal((await request({ scenarioId: 'unknown' })).status, 400)
  assert.equal((await request(null)).status, 400)
  assert.equal((await request('not json')).status, 400)
  assert.equal((await request(' '.repeat(1025))).status, 413)
  assert.equal((await request('{}', { headers: { 'Content-Type': 'text/plain' } })).status, 415)
})

test('missing credentials return actionable 503 without issuing token', async (t) => {
  const request = await withServer(t, {})
  const response = await request()
  assert.equal(response.status, 503)
  const body = await response.json()
  assert.match(body.error, /LiveKit/)
  assert.equal(body.participantToken, undefined)
})
