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

from models import (ConnectionRequest, ConnectionResponse, FinishRequest, Profile, RecordingAccess, RecordStatus,
                    ScenarioDetailsRequest, ScenarioRequest)
from record_store import RecordStore, job_metadata, read_json, unix_ms, write_json
from scenario_store import ScenarioStore, with_profile
from settings import BACKEND, DEFAULT_SCENARIO, Settings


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
            preparation = path in ("/api/livekit/token", "/api/training", "/api/scenarios/next")
            json_required = preparation or path.endswith("/finish")
            if json_required and not headers.get(b"content-type", b"").lower().startswith(b"application/json"):
                return await JSONResponse({"error": "JSON 요청이 필요합니다."}, status_code=415)(scope, receive, no_cache)
            # 통화 준비에는 이름·생년월일과 휴대폰에 쌓인 수집 정보(한글 값 여러 개)가 실린다.
            limit = 4096 if preparation else 256000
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

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            await scenarios.close()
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

    # 앱이 "아무때나 전화"를 예약할 때·홈 화면이 열릴 때 어떤 시나리오로 걸지 묻는다 (FCM 대신).
    # 이 이용자의 나이대·이미 아는 항목으로 시나리오 ID와 수신 화면에 띄울 발신 번호를 바로 주고,
    # instruction은 뒤에서 만든다. (모르는 번호처럼 이름 없이 번호만. 생성이 꺼져 있으면 기본 시나리오)
    @app.post("/api/scenarios/next")
    async def next_scenario(body: ScenarioRequest):
        scenario = await scenarios.next(body.ageGroup, body.knownPda or ())
        return {"scenarioId": scenario["scenarioId"], "callerNumber": scenario["callerNumber"]}

    # 이전 앱용 (GET만 아는 이미 설치된 APK): 이용자 정보 없이 만든다.
    @app.get("/api/scenarios/next")
    async def next_scenario_without_profile():
        return await next_scenario(ScenarioRequest())

    def require_livekit_settings():
        values = [settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret]
        if not settings.livekit_url.startswith(("ws://", "wss://")) or any(not value or "your-" in value for value in values):
            raise HTTPException(503, "서버의 LiveKit URL과 API 키 설정을 확인해 주세요.")

    async def prepare(body: ConnectionRequest):
        # 만드는 중이면 잠깐 기다리고, 만들지 못했으면 기본 시나리오와 바꾼 이유가 온다.
        scenario, fallback = await scenarios.wait(body.scenarioId)
        if scenario is None:
            logger.warning("입장권 요청 거절: 저장된 시나리오가 없음 (%s)", body.scenarioId)
            raise HTTPException(404, "시나리오를 찾을 수 없습니다.")
        # my-agent는 prompts·structured_output으로 대화한다. 이름·생년월일은 지시문 맨 앞에 붙이고 자리표시자를 채워 넘긴다.
        prompts = with_profile(scenario, body.profile, body.knownPda)
        if prompts is None:
            logger.warning("시나리오 %s의 자리표시자를 채울 이용자 정보가 없어 기본 시나리오로 연결합니다.", body.scenarioId)
            scenario, fallback = DEFAULT_SCENARIO, "missing_trainee_info"
            prompts = with_profile(scenario, body.profile, body.knownPda)
        # 기록(평가에 쓰는 scenario)과 에이전트 메모가 같은 시나리오를 가리키도록 바꾼 시나리오를 넘긴다.
        return await store.create(body, scenario, prompts, fallback)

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
            await asyncio.to_thread(write_json, room_path, {"roomName": room})
            # 방에 넘겼으니 이름·생년월일·수집 정보가 채워진 지시문은 기록에서 지운다. 기록에는 항목 코드만 남긴다.
            session.pop("jobMetadata")
            await asyncio.to_thread(write_json, directory / "session.json", session)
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
        # 통화할 수 없는 서버면 이름·생년월일이 든 기록을 쓰기 전에 거절한다 (/api/livekit/token과 같게).
        require_livekit_settings()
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

    # 훈련 후 자세히 보기 (개발자 모드): 이 통화의 시나리오 파일과 my-agent에 넘긴 job metadata.
    # 값이 채워진 지시문은 서버에 남기지 않으므로, 앱이 준비 때 보낸 수집 정보를 다시 받아 같은 함수로 다시 만든다.
    # 통화 중에 대본을 미리 보지 못하게 종료 기록(/finish)이 있어야 준다.
    @app.post("/api/training/{training_id}/scenario")
    async def training_scenario(training_id: UUID, body: ScenarioDetailsRequest,
                                session: Annotated[dict, Depends(authorized)]):
        directory = store.directory(str(training_id))
        if not await asyncio.to_thread((directory / "finish.json").exists):
            raise HTTPException(409, "통화 종료 기록이 저장된 뒤에 볼 수 있습니다.")
        scenario = await asyncio.to_thread(scenarios.get, session["scenario"]["scenarioId"])
        if scenario is None:
            raise HTTPException(404, "시나리오를 찾을 수 없습니다.")
        profile = Profile.model_validate(session["profile"]) if session.get("profile") else None
        prompts = with_profile(scenario, profile, body.knownPda)
        # 기본 시나리오로 바꿨으면 요청한 시나리오 파일(생성 실패 이유가 남아 있음)도 같이 준다.
        requested = session.get("requestedScenarioId")
        return {"scenario": scenario,
                "jobMetadata": job_metadata(scenario, session["trainingId"], prompts) if prompts else None,
                "fallbackReason": session.get("fallbackReason"),
                "requestedScenario": await asyncio.to_thread(read_json, scenarios.root / f"{requested}.json")
                if requested else None}

    @app.post("/api/training/{training_id}/retry", status_code=202, response_model=RecordStatus)
    async def retry(training_id: UUID, _session: Annotated[dict, Depends(authorized)]):
        return await store.status(str(training_id), retry=True)

    return app


if __name__ == "__main__":
    import uvicorn
    from dotenv import load_dotenv
    load_dotenv(BACKEND / ".env")
    # 시나리오 생성·입장권 발급 같은 디버깅 로그를 터미널에 보여준다.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Settings.from_env()
    uvicorn.run(create_app(config), host=config.host, port=config.port)
