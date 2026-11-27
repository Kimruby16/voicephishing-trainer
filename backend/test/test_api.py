import asyncio
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from models import ConnectionResponse, RecordingAccess
from record_store import read_json, write_json
from scenario_store import (BIRTH_FIELD, BIRTH_RULES, GENERATOR_INSTRUCTIONS_PATH, GENERATOR_MODELS,
                            GENERATOR_SCHEMA_PATH, PROMPTS_PATH, ScenarioStore, caller_number, generate_instruction, with_profile)
from server import create_app
from settings import CALLER, DEFAULT_SCENARIO, SCENARIO, Settings
from test_evaluation_http import provider

SECRET = "test-secret-with-at-least-thirty-two-characters"
CLIENT = {"appVersion": "test", "buildType": "dev", "platform": "web"}


@pytest.fixture
def service(tmp_path):
    settings = Settings(data_dir=tmp_path, livekit_url="wss://test.livekit.cloud",
                        livekit_api_key="test-key", livekit_api_secret=SECRET)
    with TestClient(create_app(settings)) as client:
        yield client, tmp_path


def connect(client):
    response = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"],
                         "userId": str(uuid4()), "client": CLIENT})
    assert response.status_code == 200
    data = response.json()
    access = data["recording"]
    headers = {"Authorization": f"Bearer {access['recordToken']}"}
    return data, headers, f"/api/training/{access['trainingId']}"


def prepare_training(client):
    response = client.post("/api/training", json={"scenarioId": SCENARIO["scenarioId"],
                           "userId": str(uuid4()), "client": CLIENT})
    assert response.status_code == 200
    access = response.json()
    headers = {"Authorization": f"Bearer {access['recordToken']}"}
    return access, headers, f"/api/training/{access['trainingId']}"


# 다음 전화 시나리오: 시나리오 생성이 꺼져 있으면 기본 시나리오의 ID와 발신 번호를 준다.
def test_next_scenario_without_generator_gives_default(service):
    client, _root = service
    response = client.get("/api/scenarios/next")
    assert response.status_code == 200
    assert response.json() == {"scenarioId": SCENARIO["scenarioId"], "callerNumber": CALLER["displayNumber"]}


INSTRUCTION = {"prompts": {"default_agent": {"agent_instructions": "역할", "greeting_instructions": "첫마디"},
                           "user_data_task": {"task_instructions": "캐묻기"}},
               "structured_output": {"fields": []}}


async def successful_fetch(_settings, _prompt):
    return INSTRUCTION


def scenario_settings(tmp_path, **values):
    return Settings(data_dir=tmp_path / "training", scenario_dir=tmp_path / "scenarios",
                    gemini_api_key="local-test-key", scenario_generation_enabled=True, **values)


def unused_count(store):
    return len(store.unused())


# 안 쓴 instruction이 2개면 3개만 만들어 5개를 채우고, 5개면 더 만들지 않는다.
def test_fill_makes_only_missing_instructions(tmp_path):
    sent = []

    async def fetch(_settings, prompt):
        sent.append(prompt)
        return INSTRUCTION

    store = ScenarioStore(scenario_settings(tmp_path), fetch=fetch)
    for index in range(2):
        write_json(tmp_path / "scenarios" / f"old-{index}.json",
                   {"scenarioId": f"old-{index}", "createdAtUnixMs": index, **INSTRUCTION})

    async def run():
        await store.fill()
        await store.fill()
    asyncio.run(run())

    assert len(sent) == 3 and unused_count(store) == 5
    # 새로 만든 파일: 보낸 수법 문장, 수법에 맞는 모양의 발신 번호
    prompts = {prompt["id"]: prompt for prompt in read_json(PROMPTS_PATH)["prompts"]}
    created = [scenario for scenario in store.unused() if not scenario["scenarioId"].startswith("old-")]
    assert sorted(sent) == sorted(f"{prompts[s['promptId']]['prompt']}\n{BIRTH_RULES[prompts[s['promptId']]['birth']]}"
                                  for s in created)
    for saved in created:
        prompt = prompts[saved["promptId"]]
        assert saved["prompts"] == INSTRUCTION["prompts"] and saved["persona"] == prompt["label"]
        # 생년월일을 캐내는 수법이면 생성 모델이 빠뜨린 생년월일 수집 항목을 서버가 채운다.
        assert saved["birthUse"] == prompt["birth"]
        assert saved["structured_output"]["fields"] == ([BIRTH_FIELD] if prompt["birth"] == "target" else [])
        assert saved["caseType"] == prompt["id"].rsplit("-", 1)[0]
        pattern = r"^15\d\d-\d{4}$" if saved["caseType"] in ("bank", "card") else r"^02-\d{4}-\d{4}$"
        assert re.match(pattern, saved["callerNumber"])


# 한 번 나간 instruction은 다시 나가지 않고, 안 쓴 게 없으면 기본 시나리오를 준다.
def test_next_never_gives_same_instruction_twice(tmp_path):
    store = ScenarioStore(scenario_settings(tmp_path), fetch=successful_fetch)

    async def run():
        await store.fill()
        return [await store.next() for _ in range(6)]
    given = asyncio.run(run())

    ids = [scenario["scenarioId"] for scenario in given[:5]]
    assert len(set(ids)) == 5 and DEFAULT_SCENARIO["scenarioId"] not in ids
    for scenario_id in ids:
        assert "issuedAtUnixMs" in read_json(tmp_path / "scenarios" / f"{scenario_id}.json")
    assert given[5] is DEFAULT_SCENARIO and unused_count(store) == 0


# 생성이 실패하면 파일을 남기지 않고, /next는 기본 시나리오를 준다.
@pytest.mark.parametrize("error", [OSError("모든 Gemini 모델 실패"), ValueError("Empty instruction"), KeyError("prompts")])
def test_failed_generation_leaves_no_file(tmp_path, error):
    async def fetch(_settings, _prompt):
        raise error

    with TestClient(create_app(scenario_settings(tmp_path), scenarios=ScenarioStore(scenario_settings(tmp_path), fetch=fetch))) as client:
        data = client.get("/api/scenarios/next").json()
    assert data == {"scenarioId": SCENARIO["scenarioId"], "callerNumber": CALLER["displayNumber"]}
    assert not list((tmp_path / "scenarios").glob("*.json"))


# LiteLLM이 로컬 Gemini 대역에 요청한다. 첫 모델이 503이면 목록의 다음 모델에 지침·스키마를 보낸다.
def test_generate_instruction_falls_back_to_next_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "local-test-key")
    monkeypatch.setenv("SCENARIO_MODELS", " models/gemini-3.5-flash, gemini/gemini-3.5-flash, ,gemini/gemini-3.8-flash ")
    with provider(monkeypatch, status=(503, 200), output=json.dumps(INSTRUCTION)) as requests:
        assert asyncio.run(generate_instruction(Settings.from_env(), "검사 사칭 수법")) == INSTRUCTION
    assert [request["path"] for request in requests] == [
        f"/v1beta/models/{model}:generateContent" for model in ("gemini-3.5-flash", "gemini-3.8-flash")]
    body = requests[1]["body"]
    assert body["contents"][0]["parts"][0]["text"] == "검사 사칭 수법"
    assert body["system_instruction"]["parts"][0]["text"] == GENERATOR_INSTRUCTIONS_PATH.read_text(encoding="utf-8")
    config = body["generationConfig"]
    assert config["response_mime_type"] == "application/json"
    assert config["response_json_schema"] == read_json(GENERATOR_SCHEMA_PATH)
    assert config["thinkingConfig"]["thinkingLevel"] == "high"


# HTTP 200인데 본문이 JSON이 아니어도(SDK가 JSONDecodeError) 다음 모델로 넘어간다.
def test_generate_instruction_falls_back_on_unparsable_response(monkeypatch):
    with provider(monkeypatch, output=json.dumps(INSTRUCTION), raw=(b"<html>not json</html>",)) as requests:
        assert asyncio.run(generate_instruction(Settings(gemini_api_key="local-test-key"), "수법")) == INSTRUCTION
    assert [request["path"] for request in requests] == [
        f"/v1beta/models/{model}:generateContent" for model in GENERATOR_MODELS[:2]]


# HTTP 200이어도 덜 끝났거나 JSON이 깨졌거나 필드가 빠졌으면 다음 모델로 넘어간다.
@pytest.mark.parametrize(("text", "finish"), [(json.dumps(INSTRUCTION), "MAX_TOKENS"), ("{not json", "STOP"),
                                              (json.dumps({"prompts": INSTRUCTION["prompts"]}), "STOP")])
def test_generate_instruction_falls_back_on_bad_content(monkeypatch, text, finish):
    bad = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}]})
    with provider(monkeypatch, output=json.dumps(INSTRUCTION), raw=(bad.encode(),)) as requests:
        assert asyncio.run(generate_instruction(Settings(gemini_api_key="local-test-key"), "수법")) == INSTRUCTION
    assert len(requests) == 2


# Vercel 생성기 시절의 structured_output 없는 파일이나 fields가 깨진 파일은 내주지 않고, 풀을 새로 채운다.
@pytest.mark.parametrize("structured_output", [
    None, {}, {"schema_name": "x"}, {"fields": "PDA-007"}, {"fields": [{"name": "PDA-007"}]},
    {"fields": [{"name": "PDA-007", "type": "date", "description": "d"}]},
])
def test_legacy_instruction_without_structured_output_is_skipped(tmp_path, structured_output):
    store = ScenarioStore(scenario_settings(tmp_path), fetch=successful_fetch)
    write_json(tmp_path / "scenarios" / "legacy-1.json",
               {"scenarioId": "legacy-1", **INSTRUCTION, "structured_output": structured_output})
    assert store.get("legacy-1") is None and unused_count(store) == 0
    asyncio.run(store.fill())
    assert unused_count(store) == 5


# 모든 모델이 실패하면 OSError를 내서 ScenarioStore.create()가 로그만 남기게 한다.
def test_generate_instruction_raises_oserror_when_all_models_fail(monkeypatch):
    with provider(monkeypatch, status=503) as requests:
        with pytest.raises(OSError) as failure:
            asyncio.run(generate_instruction(Settings(gemini_api_key="local-test-key"), "수법"))
    assert failure.value.__cause__.status_code == 503
    assert len(requests) == len(GENERATOR_MODELS)


def test_refill_waits_in_background_until_server_shutdown(tmp_path, monkeypatch):
    settings = scenario_settings(tmp_path)

    async def check():
        startup_filled = asyncio.Event()
        requested = asyncio.Event()
        cancelled = asyncio.Event()

        async def pending_fetch(_settings, _prompt):
            requested.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        store = ScenarioStore(settings, fetch=successful_fetch)
        await store.fill()
        store.fetch = pending_fetch
        fill = store.fill

        async def observed_fill():
            await fill()
            startup_filled.set()

        monkeypatch.setattr(store, "fill", observed_fill)
        app = create_app(settings, scenarios=store)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(startup_filled.wait(), timeout=2)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://local") as client:
                for _ in range(5):
                    response = await asyncio.wait_for(client.get("/api/scenarios/next"), timeout=2)
                    assert response.json()["scenarioId"] != DEFAULT_SCENARIO["scenarioId"]
                await asyncio.wait_for(requested.wait(), timeout=2)
                response = await asyncio.wait_for(client.get("/api/scenarios/next"), timeout=2)
                assert response.json()["scenarioId"] == DEFAULT_SCENARIO["scenarioId"]
                assert not cancelled.is_set()
        assert cancelled.is_set()

    asyncio.run(check())


# 풀에서 받은 시나리오 ID로 받기를 누르면 입장권이 나오고, agent 메모에 그 ID가 실린다.
def test_pool_scenario_id_gets_token(tmp_path, rooms):
    settings = scenario_settings(tmp_path, livekit_url="wss://test.livekit.cloud",
                                 livekit_api_key="test-key", livekit_api_secret=SECRET)
    store = ScenarioStore(settings, fetch=successful_fetch)
    asyncio.run(store.fill())
    with TestClient(create_app(settings, scenarios=store)) as client:
        scenario_id = client.get("/api/scenarios/next").json()["scenarioId"]
        response = client.post("/api/livekit/token", json={"scenarioId": scenario_id})
    assert scenario_id != DEFAULT_SCENARIO["scenarioId"]
    assert response.status_code == 200
    # my-agent는 서버가 방을 만들 때 넘긴 메모의 prompts·structured_output으로 대화한다.
    dispatch = rooms[response.json()["roomName"]]
    metadata = dispatch["metadata"]
    assert dispatch["agentName"] == "assistant-capstone-2026" and metadata["scenarioId"] == scenario_id
    # 통화 기록에도 고정값이 아니라 이 시나리오의 수법·발신 번호가 남는다.
    saved = read_json(tmp_path / "scenarios" / f"{scenario_id}.json")
    assert metadata["prompts"] == with_profile(saved, None) and metadata["structured_output"] == saved["structured_output"]
    session = read_json(tmp_path / "training" / response.json()["recording"]["trainingId"] / "session.json")
    assert session["scenario"] == {"scenarioId": scenario_id, "scenarioVersion": 1,
                                   "caseCategory": "agency", "caseType": saved["caseType"]}
    assert session["caller"] == {"callerId": "C1", "persona": saved["persona"],
                                 "displayName": saved["callerNumber"], "displayNumber": saved["callerNumber"]}


def test_caller_number_shape_by_case_type():
    for _ in range(50):
        assert re.match(r"^02-[2-9]\d{3}-\d{4}$", caller_number("nts"))
        assert re.match(r"^15(88|99|77|66)-\d{4}$", caller_number("bank"))


def finish_payload(origin, reason="completed"):
    return {"endReason": reason, "endedAtUnixMs": origin + 2000,
            "clockUncertaintyMs": 5, "buttonPressEvents": [{"eventId": "P1", "pressedAtUnixMs": origin + 500}]}


def captured(origin):
    return {"startedAtUnixMs": origin, "callers": [{**CALLER, "joinedAtMs": 0}], "issues": [],
            "turns": [{"speaker": "C1", "startMs": 0, "endMs": 700, "text": "발신자 원문"},
                      {"speaker": "trainee", "startMs": 500, "endMs": 1500, "text": " 수신자 원문 "}]}


def wait_status(client, url, headers, expected):
    for _ in range(100):
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        data = response.json()
        if data["status"] in expected:
            return data
        time.sleep(0.01)
    pytest.fail("record did not reach expected status")


def test_health_and_contract_do_not_require_provider_credentials(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert client.get("/api/health").json() == {"ok": True}
        for path in ("/api/livekit/token", "/api/training"):
            assert client.post(path, json={"scenarioId": SCENARIO["scenarioId"]}).status_code == 503
        assert not list(tmp_path.iterdir())
        contract = client.get("/openapi.json").json()
        assert contract["components"]["schemas"]["TrainingRecord"]["properties"]["schemaVersion"]["const"] == 4
        assert client.get("/docs").status_code == 404


def test_prepared_training_token_creates_room_with_saved_metadata(service, rooms):
    client, root = service
    access, headers, url = prepare_training(client)
    assert access == RecordingAccess.model_validate(access).model_dump(mode="json")
    assert not rooms
    directory = root / access["trainingId"]
    session = read_json(directory / "session.json")
    response = client.post(url + "/token", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data == ConnectionResponse.model_validate(data).model_dump(mode="json")
    assert data["recording"]["trainingId"] == access["trainingId"]
    assert data["recording"]["recordToken"] == access["recordToken"]
    assert data["recording"]["serverTimeUnixMs"] >= access["serverTimeUnixMs"]
    room = data["roomName"]
    assert rooms[room] == {"agentName": client.app.state.settings.agent_name,
                           "metadata": json.loads(session["jobMetadata"])}
    saved_room = read_json(directory / "room.json")
    assert saved_room["roomName"] == room


def test_prepared_training_only_issues_one_token(service, rooms):
    client, _root = service
    _, headers, url = prepare_training(client)
    assert client.post(url + "/token", headers=headers).status_code == 200
    response = client.post(url + "/token", headers=headers)
    assert response.status_code == 409
    assert response.json() == {"error": "이미 입장권을 받은 훈련입니다."}
    assert len(rooms) == 1


@pytest.mark.parametrize("route", ["token", "cancel"])
def test_prepared_training_rejects_wrong_bearer(service, route):
    client, _root = service
    access, _, url = prepare_training(client)
    wrong_token = ("1" if access["recordToken"].startswith("0") else "0") + access["recordToken"][1:]
    assert client.post(f"{url}/{route}", headers={"Authorization": f"Bearer {wrong_token}"}).status_code == 404


def test_cancel_prepared_training_removes_record(service):
    client, root = service
    access, headers, url = prepare_training(client)
    response = client.post(url + "/cancel", headers=headers)
    assert response.status_code == 204 and response.content == b""
    assert not (root / access["trainingId"]).exists()
    assert access["trainingId"] not in client.app.state.store.locks
    assert client.get(url, headers=headers).status_code == 404
    assert client.post(url + "/token", headers=headers).status_code == 404


@pytest.mark.parametrize("started_by", ["token", "finish"])
def test_cancel_started_training_preserves_record(service, started_by):
    client, root = service
    access, headers, url = prepare_training(client)
    if started_by == "token":
        assert client.post(url + "/token", headers=headers).status_code == 200
    else:
        assert client.post(url + "/finish", headers=headers,
                           json=finish_payload(access["serverTimeUnixMs"])).status_code == 202
    response = client.post(url + "/cancel", headers=headers)
    assert response.status_code == 409
    assert response.json() == {"error": "이미 시작한 훈련입니다."}
    assert (root / access["trainingId"] / "session.json").exists()


def test_prepare_training_requires_known_scenario(service):
    client, _root = service
    response = client.post("/api/training", json={"scenarioId": "prosecutor-01-missing"})
    assert response.status_code == 404
    assert response.json() == {"error": "시나리오를 찾을 수 없습니다."}


def test_prepare_training_requires_json_and_limits_body(service):
    client, _root = service
    assert client.post("/api/training", content="{}").status_code == 415
    assert client.post("/api/training", content=" " * 1025, headers={"Content-Type": "application/json"}).status_code == 413


def test_token_permissions_metadata_and_no_secrets_on_disk(service, rooms):
    client, root = service
    data, _, _ = connect(client)
    claims = jwt.decode(data["participantToken"], SECRET, algorithms=["HS256"], options={"verify_aud": False})
    assert claims["sub"] == data["participantIdentity"]
    assert claims["video"]["room"] == data["roomName"]
    assert claims["video"]["canPublishSources"] == ["microphone"]
    assert claims["video"]["canPublishData"] is False
    assert claims["exp"] - claims["nbf"] <= 300
    # 시나리오 대본은 훈련자가 디코딩할 수 있는 토큰이 아니라 서버가 만든 방의 에이전트 지정에만 실린다.
    assert "roomConfig" not in claims
    metadata = rooms[data["roomName"]]["metadata"]
    assert metadata == {"scenarioId": SCENARIO["scenarioId"], "trainingId": data["recording"]["trainingId"],
                        "prompts": with_profile(DEFAULT_SCENARIO, None),
                        "structured_output": DEFAULT_SCENARIO["structured_output"]}
    session_text = (root / data["recording"]["trainingId"] / "session.json").read_text(encoding="utf-8")
    assert data["recording"]["recordToken"] not in session_text
    assert SECRET not in session_text
    assert data["participantToken"] not in session_text


# LiveKit에 방을 못 만들면 토큰을 주지 않는다.
def test_room_creation_failure_gives_503(service, monkeypatch):
    client, _root = service

    async def fail(*_args):
        raise OSError("livekit down")

    monkeypatch.setattr("server.create_room", fail)
    response = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"]})
    assert response.status_code == 503 and "participantToken" not in response.json()


def test_input_limits_origins_and_methods(service):
    client, _ = service
    assert client.post("/api/livekit/token", json={"scenarioId": "Bad ID!"}).status_code == 422
    assert client.post("/api/livekit/token", json={"scenarioId": "../secrets"}).status_code == 422
    missing = client.post("/api/livekit/token", json={"scenarioId": "prosecutor-01-missing"})
    assert missing.status_code == 404 and "error" in missing.json()
    assert client.post("/api/livekit/token", content="bad", headers={"Content-Type": "application/json"}).status_code == 422
    assert client.post("/api/livekit/token", content="{}", headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.post("/api/livekit/token", content=" " * 1025, headers={"Content-Type": "application/json"}).status_code == 413
    bad = client.get("/api/health", headers={"Origin": "https://untrusted.example"})
    assert bad.status_code == 403 and "error" in bad.json()
    allowed = client.options("/api/livekit/token", headers={"Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    wrong_method = client.get("/api/livekit/token")
    assert wrong_method.status_code == 405 and "error" in wrong_method.json()


def test_finish_durable_file_overlap_and_identical_retry(service):
    client, root = service
    data, headers, url = connect(client)
    directory = root / data["recording"]["trainingId"]
    origin = time.time_ns() // 1_000_000 - 2500
    write_json(directory / "capture.json", captured(origin))
    payload = finish_payload(origin)
    assert client.get(url).status_code == 404
    assert client.get(url, headers={"Authorization": "Bearer " + "f" * 64}).status_code == 404
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    saved = wait_status(client, url, headers, {"saved", "error"})
    assert saved["status"] == "saved"
    disk = read_json(directory / "record.json")
    assert saved["record"] == disk
    assert disk["schemaVersion"] == 4
    assert disk["turns"][1]["text"] == " 수신자 원문 "
    assert disk["turns"][1]["startMs"] < disk["turns"][0]["endMs"]
    assert disk["buttonPressEvents"] == [{"eventId": "P1", "pressedAtMs": 500}]
    assert disk["redFlagEvents"] == []
    assert disk["evaluation"]["status"] == "not_configured"
    assert all(disk["evaluation"][key] is None for key in ("totalSegments", "foundSegments", "falsePositiveCount"))
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    assert client.post(url + "/finish", json={**payload, "endReason": "trainee_hangup"}, headers=headers).status_code == 400
    assert read_json(directory / "record.json") == disk
    assert not list(directory.glob("*.tmp"))


def test_manual_hangup_saves_and_reports_unconfigured_evaluation(service):
    client, root = service
    data, headers, url = connect(client)
    directory = root / data["recording"]["trainingId"]
    origin = time.time_ns() // 1_000_000 - 2500
    write_json(directory / "capture.json", captured(origin))

    payload = finish_payload(origin, "trainee_hangup")
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    saved = wait_status(client, url, headers, {"saved"})
    assert saved["record"]["call"]["endReason"] == "trainee_hangup"
    evaluation = saved["record"]["evaluation"]
    assert evaluation["status"] == "not_configured"
    assert evaluation["responseBehaviorScore"] == 60
    assert evaluation["totalScore"] is None
    assert saved["record"]["buttonPressEvents"] == [{"eventId": "P1", "pressedAtMs": 500}]


def test_null_timing_remains_null_in_http_response(service):
    client, root = service
    data, headers, url = connect(client)
    origin = time.time_ns() // 1_000_000 - 2500
    source = captured(origin)
    source["turns"][1]["startMs"] = source["turns"][1]["endMs"] = None
    write_json(root / data["recording"]["trainingId"] / "capture.json", source)
    assert client.post(url + "/finish", json=finish_payload(origin), headers=headers).status_code == 202
    saved = wait_status(client, url, headers, {"partial", "error"})
    assert saved["status"] == "partial"
    assert saved["record"]["turns"][1]["startMs"] is None
    assert saved["record"]["turns"][1]["text"] == " 수신자 원문 "


def test_missing_capture_reports_error_and_retry_recovers(service):
    client, root = service
    data, headers, url = connect(client)
    origin = time.time_ns() // 1_000_000 - 2500
    payload = finish_payload(origin)
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    assert wait_status(client, url, headers, {"error"})["code"] == "capture_missing"
    write_json(root / data["recording"]["trainingId"] / "capture.json", captured(origin))
    assert client.post(url + "/retry", headers=headers).status_code == 202
    assert wait_status(client, url, headers, {"saved", "error"})["status"] == "saved"


def test_legacy_v3_record_is_read_without_rewriting(service):
    client, root = service
    data, headers, url = connect(client)
    path = root / data["recording"]["trainingId"] / "record.json"
    record = {"schemaVersion": 3, "capture": {"status": "complete"}, "turns": [{"text": "이전 원문"}]}
    write_json(path, record)
    before = path.read_bytes()
    assert client.get(url, headers=headers).json()["record"] == record
    assert path.read_bytes() == before


@pytest.mark.parametrize("change", [
    {"clockUncertaintyMs": True}, {"clockUncertaintyMs": -1}, {"clockUncertaintyMs": 60001},
    {"buttonPressEvents": [{"eventId": "P1", "pressedAtUnixMs": True}]},
])
def test_invalid_finish_input_is_not_saved(service, change):
    client, root = service
    data, headers, url = connect(client)
    origin = time.time_ns() // 1_000_000 - 2500
    assert client.post(url + "/finish", json={**finish_payload(origin), **change}, headers=headers).status_code == 422
    assert not (root / data["recording"]["trainingId"] / "finish.json").exists()


# my-agent 통화: 앱이 /finish로 보낸 전사로 기록을 만들고, 출처를 앱 전사로 표시한다.
@pytest.mark.parametrize("collected_pda", [None, ["PDA-003", "PDA-013"]])
def test_client_capture_builds_record(service, collected_pda):
    client, root = service
    data, headers, url = connect(client)
    directory = root / data["recording"]["trainingId"]
    origin = time.time_ns() // 1_000_000 - 2500
    payload = {**finish_payload(origin), "capture": {"startedAtUnixMs": origin, "turns": captured(origin)["turns"]}}
    if collected_pda is not None:
        payload["capture"]["collectedPda"] = collected_pda
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    record = wait_status(client, url, headers, {"saved", "partial", "error"})["record"]
    assert [(turn["speaker"], turn["text"]) for turn in record["turns"]] == [("C1", "발신자 원문"), ("trainee", " 수신자 원문 ")]
    assert record["callers"] == [{**CALLER, "joinedAtMs": 0}]
    assert record["capture"]["status"] == "complete"
    assert record["capture"]["callerTranscript"] == record["capture"]["traineeTranscript"] == "livekit-transcription"
    assert (record["capture"]["callerTiming"], record["capture"]["traineeTiming"]) == ("client-transcription", "client-speaking")
    assert record["collectedPda"] == read_json(directory / "record.json")["collectedPda"] == collected_pda
    assert "capture" not in read_json(directory / "finish.json")


@pytest.mark.parametrize("prepared", [False, True], ids=["legacy-token", "prepared-training"])
def test_client_capture_manual_hangup_after_one_greeting(service, monkeypatch, prepared):
    client, _root = service
    if prepared:
        _, headers, url = prepare_training(client)
        assert client.post(url + "/token", headers=headers).status_code == 200
    else:
        _, headers, url = connect(client)
    analyze = AsyncMock(return_value={"redFlagEvents": [], "recognitionExpressions": []})
    monkeypatch.setattr(client.app.state.store, "analyzer", SimpleNamespace(configured=True, analyze=analyze))
    origin = time.time_ns() // 1_000_000 - 2500
    turn = {"speaker": "C1", "text": "안녕하세요.", "startMs": 0, "endMs": 400}
    payload = {**finish_payload(origin, "trainee_hangup"), "buttonPressEvents": [],
               "capture": {"startedAtUnixMs": origin, "turns": [turn]}}
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        record = client.get(url, headers=headers).json().get("record")
        if record and record["evaluation"]["status"] == "complete":
            break
        time.sleep(0.01)
    else:
        pytest.fail("직접 종료 평가가 완료되지 않았습니다.")
    assert record["evaluation"]["scoreStatus"] == "no_targets"
    assert record["evaluation"]["responseBehaviorScore"] == 60
    assert record["evaluation"]["totalScore"] is None
    assert record["buttonPressEvents"] == []
    analyze.assert_awaited_once_with([{"seq": 1, **turn}])


# 발신자 말이 없는 전사는 평가할 수 없으므로 기록이 partial이 된다.
@pytest.mark.parametrize("end_reason", ["completed", "trainee_hangup"])
def test_trainee_only_capture_is_partial(service, end_reason):
    client, _root = service
    _data, headers, url = connect(client)
    origin = time.time_ns() // 1_000_000 - 2500
    turns = captured(origin)["turns"][1:]
    payload = {**finish_payload(origin, end_reason), "capture": {"startedAtUnixMs": origin, "turns": turns}}
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    saved = wait_status(client, url, headers, {"saved", "partial", "error"})
    assert saved["status"] == "partial" and "caller_transcript_missing" in saved["record"]["capture"]["issues"]
    assert saved["record"]["evaluation"]["responseBehaviorScore"] is None


@pytest.mark.parametrize("capture, code", [
    ({"turns": [{"speaker": "C2", "text": "말", "startMs": 0, "endMs": 1}]}, 422),
    ({"turns": [{"speaker": "trainee", "text": "말", "startMs": 800, "endMs": 400}]}, 422),
    ({"collectedPda": ["PDA-1"]}, 422),
    ({"collectedPda": ["RF01"]}, 422),
    ({"collectedPda": ["PDA-٣٠٠"]}, 422),
    ({"collectedPda": [f"PDA-{index:03d}" for index in range(1, 40)]}, 422),
    ({"startedAtUnixMs": 0}, 400),
])
def test_invalid_client_capture_is_not_saved(service, capture, code):
    client, root = service
    data, headers, url = connect(client)
    origin = time.time_ns() // 1_000_000 - 2500
    capture = {"startedAtUnixMs": origin, "turns": [], **capture}
    assert client.post(url + "/finish", json={**finish_payload(origin), "capture": capture}, headers=headers).status_code == code
    assert not (root / data["recording"]["trainingId"] / "finish.json").exists()


PROFILE = {"name": "홍길동", "birth": "1965.03.12"}


def agent_note(rooms, data):
    return rooms[data["roomName"]]["metadata"]["prompts"]["default_agent"]["agent_instructions"]


# 생년월일을 이미 아는 시나리오: 지시문 맨 앞에 이름과 말하는 모양의 생년월일이 붙는다.
def test_profile_goes_into_known_scenario_instructions(service, rooms):
    client, root = service
    response = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"], "profile": PROFILE})
    assert response.status_code == 200
    note = agent_note(rooms, response.json())
    assert note.startswith("상대방의 이름은 홍길동입니다.") and "1965년 3월 12일" in note
    assert note.endswith(DEFAULT_SCENARIO["prompts"]["default_agent"]["agent_instructions"])
    session = read_json(root / response.json()["recording"]["trainingId"] / "session.json")
    assert session["profile"] == PROFILE and session["birthUse"] == "known"


# 앱이 쓰는 경로: 수신 화면에서 보낸 프로필이 받기 뒤 만든 방의 지시문에 들어간다.
def test_profile_sent_when_preparing_goes_into_room_instructions(service, rooms):
    client, root = service
    response = client.post("/api/training", json={"scenarioId": SCENARIO["scenarioId"], "profile": PROFILE})
    assert response.status_code == 200
    access = response.json()
    assert read_json(root / access["trainingId"] / "session.json")["profile"] == PROFILE
    assert not rooms
    token = client.post(f"/api/training/{access['trainingId']}/token",
                        headers={"Authorization": f"Bearer {access['recordToken']}"})
    assert token.status_code == 200
    note = agent_note(rooms, token.json())
    assert note.startswith("상대방의 이름은 홍길동입니다.") and "1965년 3월 12일" in note
    assert note.endswith(DEFAULT_SCENARIO["prompts"]["default_agent"]["agent_instructions"])


# 프로필이 없으면 모른다고 알려 이름을 지어내지 않게 한다.
def test_no_profile_tells_agent_name_is_unknown(service, rooms):
    client, _root = service
    data, _, _ = connect(client)
    assert agent_note(rooms, data).startswith("상대방의 이름과 생년월일은 모릅니다.")


@pytest.mark.parametrize("profile", [{"name": "", "birth": "1965.03.12"}, {"name": "홍길동", "birth": "650312"},
                                     {"name": "홍길동", "birth": "1965.13.12"}, {**PROFILE, "phone": "010"}])
@pytest.mark.parametrize("path", ["/api/livekit/token", "/api/training"])
def test_invalid_profile_is_rejected(service, profile, path):
    client, root = service
    assert client.post(path, json={"scenarioId": SCENARIO["scenarioId"], "profile": profile}).status_code == 422
    assert not list(root.iterdir())


# 생년월일을 캐내는 시나리오: 지시문에 생년월일 값은 없고, 훈련자가 진짜 생년월일을 말하면 기록에 남는다.
# birthUse가 없는 예전 풀 파일도 캐내는 쪽으로 본다.
@pytest.mark.parametrize("said, disclosed", [("65년 3월 12일이요", True), ("19650312요", True),
                                             ("생년월일은 못 알려드려요", False), ("1970년 1월 1일이요", False)])
@pytest.mark.parametrize("birth_use", ["target", None])
def test_target_scenario_hides_birth_and_checks_disclosure(tmp_path, rooms, said, disclosed, birth_use):
    settings = scenario_settings(tmp_path, livekit_url="wss://test.livekit.cloud",
                                 livekit_api_key="test-key", livekit_api_secret=SECRET)
    scenario = {**DEFAULT_SCENARIO, "scenarioId": "bank-01-test", "birthUse": birth_use}
    if birth_use is None:
        del scenario["birthUse"]
    write_json(tmp_path / "scenarios" / "bank-01-test.json", scenario)
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/livekit/token", json={"scenarioId": "bank-01-test", "profile": PROFILE,
                                                           "client": CLIENT})
        assert response.status_code == 200
        data = response.json()
        note = agent_note(rooms, data)
        assert "홍길동" in note and "1965" not in note and "생년월일은 모릅니다" in note
        access = data["recording"]
        headers = {"Authorization": f"Bearer {access['recordToken']}"}
        url = f"/api/training/{access['trainingId']}"
        origin = time.time_ns() // 1_000_000 - 2500
        turns = [{"speaker": "C1", "startMs": 0, "endMs": 700, "text": "생년월일 확인 부탁드립니다"},
                 {"speaker": "trainee", "startMs": 800, "endMs": 1500, "text": said}]
        payload = {**finish_payload(origin), "capture": {"startedAtUnixMs": origin, "turns": turns}}
        assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
        record = wait_status(client, url, headers, {"saved", "partial", "error"})["record"]
    assert record["birthDisclosed"] is disclosed


# 생년월일을 이미 아는 시나리오에서는 AI가 먼저 말하므로 비교하지 않는다.
def test_known_scenario_does_not_check_disclosure(service):
    client, _root = service
    response = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"], "profile": PROFILE,
                                                       "client": CLIENT})
    access = response.json()["recording"]
    headers = {"Authorization": f"Bearer {access['recordToken']}"}
    url = f"/api/training/{access['trainingId']}"
    origin = time.time_ns() // 1_000_000 - 2500
    turns = [{"speaker": "C1", "startMs": 0, "endMs": 700, "text": "1965년 3월 12일생 맞으시죠"},
             {"speaker": "trainee", "startMs": 800, "endMs": 1500, "text": "네 65년 3월 12일 맞아요"}]
    payload = {**finish_payload(origin), "capture": {"startedAtUnixMs": origin, "turns": turns}}
    assert client.post(url + "/finish", json=payload, headers=headers).status_code == 202
    assert wait_status(client, url, headers, {"saved", "partial", "error"})["record"]["birthDisclosed"] is None
