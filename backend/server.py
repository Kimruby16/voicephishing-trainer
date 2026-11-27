"""Python HTTP API. Run from backend: python server.py"""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from livekit import api
from livekit.protocol.agent_dispatch import RoomAgentDispatch
from starlette.exceptions import HTTPException as StarletteHTTPException

from models import (ConnectionRequest, ConnectionResponse, FinishRequest, RecordingAccess, RecordStatus,
                    LiveConnectionStatus, ReconnectRequest, ReconnectAccepted)
from live_connection import ConnectionConflict, LiveConnectionStore
from record_store import RecordStore, read_json, unix_ms, write_json
from scenario_store import ScenarioStore
from settings import BACKEND, OWN_AGENT_NAME, Settings


logger = logging.getLogger("voicephishing.server")


class RequestGuard:
    """Enforce origin/media/body limits before parsing JSON; never log payloads."""
    def __init__(self, app, origins):
        self.app, self.origins = app, set(origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {key.lower(): value for key, value in scope["headers"]}

        async def no_cache(message):
            if message["type"] == "http.response.start":
                message["headers"] = [(key, value) for key, value in message.get("headers", []) if key.lower() != b"cache-control"]
                message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        origin = headers.get(b"origin", b"").decode("latin-1")
        if origin and origin not in self.origins:
            return await JSONResponse({"error": "허용되지 않은 앱 주소입니다."}, status_code=403)(scope, receive, no_cache)
        path = scope["path"]
        if scope["method"] == "POST":
            preparation = path in ("/api/livekit/token", "/api/training")
            json_required = (preparation or path.endswith("/finish")
                             or path.endswith("/connection/retry"))
            if json_required and not headers.get(b"content-type", b"").lower().startswith(b"application/json"):
                return await JSONResponse({"error": "JSON 요청이 필요합니다."}, status_code=415)(scope, receive, no_cache)
            limit = 1024 if preparation else 256000
            parts, size = [], 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                if message["type"] != "http.request":
                    continue
                chunk = message.get("body", b"")
                size += len(chunk)
                if size > limit:
                    return await JSONResponse({"error": "요청이 너무 큽니다."}, status_code=413)(scope, receive, no_cache)
                parts.append(chunk)
                if not message.get("more_body", False):
                    break
            body = b"".join(parts)
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            return await self.app(scope, replay, no_cache)
        await self.app(scope, receive, no_cache)


async def create_room(settings, room, metadata):
    """에이전트 지정과 시나리오 대본(metadata)은 서버에서 방을 만들 때만 넘긴다. 토큰에 넣으면 훈련자가 디코딩해 볼 수 있다."""
    async with api.LiveKitAPI(settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret) as livekit:
        await livekit.room.create_room(api.CreateRoomRequest(
            name=room, max_participants=2, empty_timeout=60, departure_timeout=20,
            agents=[RoomAgentDispatch(agent_name=settings.agent_name, metadata=metadata)]))


def create_app(settings: Settings | None = None, *, analyzer=None, behavior_analyzer=None, scenarios=None):
    settings = settings or Settings.from_env()
    store = RecordStore(settings, analyzer=analyzer, behavior_analyzer=behavior_analyzer)
    scenarios = scenarios or ScenarioStore(settings)
    connections = LiveConnectionStore(store)
    filling = None

    def refill_scenarios():
        nonlocal filling
        if filling is None or filling.done():
            filling = asyncio.create_task(scenarios.fill())

    @asynccontextmanager
    async def lifespan(_app):
        refill_scenarios()
        try:
            yield
        finally:
            if filling is not None:
                filling.cancel()
                await asyncio.gather(filling, return_exceptions=True)
            await store.close()

    app = FastAPI(title="Training call API", version="2.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.store, app.state.settings = store, settings
    app.add_middleware(RequestGuard, origins=settings.allowed_origins)
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins),
                       allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type", "Authorization"])

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request, error):
        return JSONResponse({"error": error.detail}, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, _error):
        return JSONResponse({"error": "요청 JSON의 필드와 값 형식을 확인해 주세요."}, status_code=422)

    @app.exception_handler(OSError)
    async def storage_error(_request, _error):
        return JSONResponse({"error": "통화 기록을 읽거나 저장하지 못했습니다."}, status_code=500)

    bearer = HTTPBearer(auto_error=False)

    async def authorized(training_id: UUID, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        authorization = f"Bearer {credentials.credentials}" if credentials else None
        session = await store.authorize(str(training_id), authorization)
        if session is None:
            raise HTTPException(404, "통화 기록을 찾을 수 없습니다.")
        return session

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    # 앱이 "아무때나 전화"를 예약할 때·홈에서 훈련하기를 누를 때 어떤 시나리오로 걸지 묻는다 (FCM 대신).
    # 미리 만들어 둔 안 쓴 instruction 하나를 바로 주고, 수신 화면에 띄울 발신 번호를 준다.
    # (모르는 번호처럼 이름 없이 번호만. 안 쓴 게 없으면 기본 시나리오)
    # 부족한 instruction은 백그라운드에서 채운다.
    @app.get("/api/scenarios/next")
    async def next_scenario():
        scenario = await scenarios.next()
        refill_scenarios()
        return {"scenarioId": scenario["scenarioId"], "callerNumber": scenario["callerNumber"]}

    def require_livekit_settings():
        values = [settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret]
        if not settings.livekit_url.startswith(("ws://", "wss://")) or any(not value or "your-" in value for value in values):
            raise HTTPException(503, "서버의 LiveKit URL과 API 키 설정을 확인해 주세요.")

    async def prepare(body: ConnectionRequest):
        scenario = scenarios.get(body.scenarioId)
        if scenario is None:
            logger.warning("입장권 요청 거절: 저장된 시나리오가 없음 (%s)", body.scenarioId)
            raise HTTPException(404, "시나리오를 찾을 수 없습니다.")
        # my-agent로 보내면 전사를 앱이 모아 /finish로 보낸다. 자체 에이전트면 에이전트가 capture.json을 쓴다.
        return await store.create(body, scenario, client_capture=settings.agent_name != OWN_AGENT_NAME)

    async def issue(training_id, record_token):
        directory = store.directory(training_id)
        room_path = directory / "room.json"
        async with store.locks.setdefault(training_id, asyncio.Lock()):
            session = await asyncio.to_thread(read_json, directory / "session.json")
            if session is None:
                raise HTTPException(404, "통화 기록을 찾을 수 없습니다.")
            if "jobMetadata" not in session or await asyncio.to_thread(room_path.exists):
                raise HTTPException(409, "이미 입장권을 받은 훈련입니다.")
            scenario = session["scenario"]
            logger.info("입장권 발급: 시나리오 %s (%s, %s), 통화 기록 %s", scenario["scenarioId"],
                        scenario["caseType"], session["caller"]["displayNumber"], training_id)
            room, participant = f"training-{uuid4()}", f"trainee-{uuid4()}"
            try:
                await create_room(settings, room, session["jobMetadata"])
            except Exception as error:
                logger.warning("LiveKit 방 만들기 실패 (%s: %s), 통화 기록 %s", type(error).__name__, error, training_id)
                raise HTTPException(503, "통화 방을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.") from error
            await asyncio.to_thread(write_json, room_path, {"roomName": room, "createdAtUnixMs": unix_ms()})
            token = (api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
                     .with_identity(participant).with_ttl(timedelta(minutes=5))
                     .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True,
                        can_subscribe=True, can_publish_data=False, can_publish_sources=["microphone"])))
        return {"serverUrl": settings.livekit_url, "participantToken": token.to_jwt(),
                "roomName": room, "participantIdentity": participant,
                "recording": {"trainingId": training_id, "recordToken": record_token, "serverTimeUnixMs": unix_ms()}}

    @app.post("/api/livekit/token", response_model=ConnectionResponse)
    async def connection(body: ConnectionRequest):
        require_livekit_settings()
        training_id, record_token = await prepare(body)
        return await issue(training_id, record_token)

    @app.post("/api/training", response_model=RecordingAccess)
    async def prepare_training(body: ConnectionRequest):
        training_id, record_token = await prepare(body)
        return {"trainingId": training_id, "recordToken": record_token, "serverTimeUnixMs": unix_ms()}

    @app.post("/api/training/{training_id}/token", response_model=ConnectionResponse)
    async def training_token(training_id: UUID, _session: Annotated[dict, Depends(authorized)],
                             credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
        require_livekit_settings()
        return await issue(str(training_id), credentials.credentials)

    @app.post("/api/training/{training_id}/cancel", status_code=204, response_class=Response)
    async def cancel(training_id: UUID, _session: Annotated[dict, Depends(authorized)]):
        try:
            await store.cancel(str(training_id))
        except FileNotFoundError as error:
            raise HTTPException(404, "통화 기록을 찾을 수 없습니다.") from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/training/{training_id}", response_model=RecordStatus)
    async def status(training_id: UUID, _session: Annotated[dict, Depends(authorized)]):
        return await store.status(str(training_id))

    @app.post("/api/training/{training_id}/finish", status_code=202, response_model=RecordStatus)
    async def finish(training_id: UUID, body: FinishRequest, session: Annotated[dict, Depends(authorized)]):
        try:
            await store.finish(str(training_id), body, session)
        except FileNotFoundError as error:
            raise HTTPException(404, "통화 기록을 찾을 수 없습니다.") from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return await store.status(str(training_id))

    @app.post("/api/training/{training_id}/retry", status_code=202, response_model=RecordStatus)
    async def retry(training_id: UUID, _session: Annotated[dict, Depends(authorized)]):
        return await store.status(str(training_id), retry=True)

    @app.get("/api/training/{training_id}/connection", response_model=LiveConnectionStatus)
    async def connection_status(training_id: UUID, session: Annotated[dict, Depends(authorized)]):
        return await connections.status(str(training_id), session)

    @app.post("/api/training/{training_id}/connection/retry", status_code=202, response_model=ReconnectAccepted)
    async def reconnect(training_id: UUID, body: ReconnectRequest, session: Annotated[dict, Depends(authorized)]):
        try:
            await connections.reconnect(str(training_id), session, body)
        except ConnectionConflict as error:
            raise HTTPException(409, str(error)) from error
        return {"status": "accepted", "requestId": body.requestId}

    return app


if __name__ == "__main__":
    import uvicorn
    from dotenv import load_dotenv
    load_dotenv(BACKEND / ".env")
    # 시나리오 생성·입장권 발급 같은 디버깅 로그를 터미널에 보여준다.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Settings.from_env()
    uvicorn.run(create_app(config), host=config.host, port=config.port)
