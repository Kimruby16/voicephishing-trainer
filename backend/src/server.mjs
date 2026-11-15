import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { pathToFileURL } from 'node:url'
import { AccessToken } from 'livekit-server-sdk'
import { RoomAgentDispatch, RoomConfiguration, TrackSource } from '@livekit/protocol'
import { createRecordStore, validateClient } from './record-store.mjs'

const SCENARIOS = new Set(['scenario-prosecutor-01'])

export function createTokenServer(env = process.env) {
  const records = createRecordStore(env)
  const origins = new Set((env.ALLOWED_ORIGINS ?? 'http://localhost:5173,http://127.0.0.1:5173,https://localhost,http://localhost,capacitor://localhost').split(',').map((value) => value.trim()))

  return createServer(async (req, res) => {
    res.setHeader('Cache-Control', 'no-store')
    res.setHeader('Vary', 'Origin')
    const send = (status, body) => {
      res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' })
      res.end(JSON.stringify(body))
    }
    const origin = req.headers.origin
    if (origin && !origins.has(origin)) return send(403, { error: '허용되지 않은 앱 주소입니다.' })
    if (origin) res.setHeader('Access-Control-Allow-Origin', origin)
    const path = req.url?.split('?')[0]
    const recordRoute = /^\/api\/training\/([^/]+)(\/finish|\/retry)?$/.exec(path || '')
    if ((path === '/api/livekit/token' || recordRoute) && req.method === 'OPTIONS') {
      res.writeHead(204, {
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, Authorization',
      })
      return res.end()
    }
    if (path === '/api/health' && req.method === 'GET') return send(200, { ok: true })
    if (recordRoute) {
      try {
        const [, id, action] = recordRoute
        const session = await records.authorize(id, req.headers.authorization)
        if (!session) return send(404, { error: '통화 기록을 찾을 수 없습니다.' })
        if (!action && req.method === 'GET') return send(200, await records.status(id))
        if (action === '/retry' && req.method === 'POST') return send(202, await records.status(id, true))
        if (action !== '/finish' || req.method !== 'POST') return send(405, { error: '허용되지 않은 요청 방식입니다.' })
        if (!req.headers['content-type']?.startsWith('application/json')) return send(415, { error: 'JSON 요청이 필요합니다.' })
        const chunks = []
        let size = 0
        for await (const chunk of req) {
          size += chunk.length
          if (size > 256_000) return send(413, { error: '요청이 너무 큽니다.' })
          chunks.push(chunk)
        }
        let body
        try { body = JSON.parse(Buffer.concat(chunks).toString('utf8')) } catch { return send(400, { error: '올바른 JSON을 보내 주세요.' }) }
        try { await records.finish(id, body, session) } catch (error) { return send(400, { error: error.message }) }
        return send(202, await records.status(id))
      } catch { return send(500, { error: '통화 기록을 읽거나 저장하지 못했습니다.' }) }
    }
    if (path !== '/api/livekit/token') return send(404, { error: '요청한 API가 없습니다.' })
    if (req.method !== 'POST') {
      res.setHeader('Allow', 'POST, OPTIONS')
      return send(405, { error: 'POST 요청을 사용해 주세요.' })
    }
    if (!req.headers['content-type']?.startsWith('application/json')) return send(415, { error: 'JSON 요청이 필요합니다.' })

    try {
      const chunks = []
      let size = 0
      for await (const chunk of req) {
        size += chunk.length
        if (size > 1024) return send(413, { error: '요청이 너무 큽니다.' })
        chunks.push(chunk)
      }
      let body
      try {
        body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
      } catch {
        return send(400, { error: '올바른 JSON을 보내 주세요.' })
      }
      if (!body || typeof body !== 'object' || !SCENARIOS.has(body.scenarioId)) return send(400, { error: '지원하지 않는 훈련 시나리오입니다.' })
      try { validateClient(body) } catch (error) { return send(400, { error: error.message }) }

      const { LIVEKIT_URL: serverUrl, LIVEKIT_API_KEY: apiKey, LIVEKIT_API_SECRET: apiSecret } = env
      if (!serverUrl || !apiKey || !apiSecret || !/^wss?:\/\//.test(serverUrl) || [serverUrl, apiKey, apiSecret].some((value) => /your-/.test(value))) {
        return send(503, { error: '서버의 LiveKit URL과 API 키 설정을 확인해 주세요.' })
      }
      const roomName = `training-${randomUUID()}`
      const recording = await records.create(body)
      const participantIdentity = `trainee-${randomUUID()}`
      const token = new AccessToken(apiKey, apiSecret, { identity: participantIdentity, ttl: '5m' })
      token.addGrant({
        roomJoin: true,
        room: roomName,
        canSubscribe: true,
        canPublish: true,
        canPublishData: false,
        canPublishSources: [TrackSource.MICROPHONE],
      })
      token.roomConfig = new RoomConfiguration({
        maxParticipants: 2,
        emptyTimeout: 60,
        departureTimeout: 20,
        agents: [new RoomAgentDispatch({
          agentName: env.LIVEKIT_AGENT_NAME || 'voicephishing-trainer',
          metadata: JSON.stringify({ scenarioId: body.scenarioId, trainingId: recording.trainingId }),
        })],
      })
      return send(200, { serverUrl, participantToken: await token.toJwt(), roomName, participantIdentity,
        recording: { ...recording, serverTimeUnixMs: Date.now() } })
    } catch {
      if (!res.headersSent) send(500, { error: '통화 접속 정보를 만들지 못했습니다. 다시 시도해 주세요.' })
    }
  })
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.PORT || 3001)
  const host = process.env.HOST || '127.0.0.1'
  createTokenServer().listen(port, host, () => console.log(`Training token server: http://${host}:${port}`))
}
