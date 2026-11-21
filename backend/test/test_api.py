import json
import time
from pathlib import Path
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from record_store import read_json, write_json
from server import create_app
from settings import CALLER, SCENARIO, Settings

SECRET = "test-secret-with-at-least-thirty-two-characters"
CLIENT = {"appVersion": "test", "buildType": "dev", "platform": "web"}


@pytest.fixture
def service(tmp_path):
    settings = Settings(data_dir=tmp_path, livekit_url="wss://test.livekit.cloud",
                        livekit_api_key="test-key", livekit_api_secret=SECRET, capture_wait_seconds=0.05)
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


# 다음 전화 시나리오: 앱이 받기 버튼에서 보낼 ID와 수신 화면용 발신자 정보를 준다.
def test_next_scenario_gives_id_and_caller(service):
    client, _root = service
    response = client.get("/api/scenarios/next")
    assert response.status_code == 200
    assert response.json() == {"scenarioId": SCENARIO["scenarioId"],
                               "callerName": CALLER["displayName"], "callerNumber": CALLER["displayNumber"]}


def finish_payload(origin):
    return {"endReason": "trainee_hangup", "endedAtUnixMs": origin + 2000,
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
        assert client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"]}).status_code == 503
        contract = client.get("/openapi.json").json()
        assert contract["components"]["schemas"]["TrainingRecord"]["properties"]["schemaVersion"]["const"] == 4
        assert client.get("/docs").status_code == 404


def test_token_permissions_metadata_and_no_secrets_on_disk(service):
    client, root = service
    data, _, _ = connect(client)
    claims = jwt.decode(data["participantToken"], SECRET, algorithms=["HS256"], options={"verify_aud": False})
    assert claims["sub"] == data["participantIdentity"]
    assert claims["video"]["room"] == data["roomName"]
    assert claims["video"]["canPublishSources"] == ["microphone"]
    assert claims["video"]["canPublishData"] is False
    assert claims["exp"] - claims["nbf"] <= 300
    metadata = json.loads(claims["roomConfig"]["agents"][0]["metadata"])
    assert metadata == {"scenarioId": SCENARIO["scenarioId"], "trainingId": data["recording"]["trainingId"]}
    session_text = (root / data["recording"]["trainingId"] / "session.json").read_text(encoding="utf-8")
    assert data["recording"]["recordToken"] not in session_text
    assert SECRET not in session_text
    assert data["participantToken"] not in session_text


def test_input_limits_origins_and_methods(service):
    client, _ = service
    assert client.post("/api/livekit/token", json={"scenarioId": "unknown"}).status_code == 422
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
    assert client.post(url + "/finish", json={**payload, "endReason": "completed"}, headers=headers).status_code == 400
    assert read_json(directory / "record.json") == disk
    assert not list(directory.glob("*.tmp"))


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
