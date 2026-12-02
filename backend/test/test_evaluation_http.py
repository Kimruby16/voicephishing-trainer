"""Real SDK -> local HTTP provider -> real API/storage. No external Gemini calls."""
import asyncio
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from evaluation import EvaluationFailure, GeminiAnalyzer, SYSTEM_INSTRUCTION, evaluation_thinking, validate_and_score
from record_store import read_json, write_json
from server import create_app
from settings import CALLER, DEFAULT_EVALUATION_MODEL, DEFAULT_EVALUATION_MODELS, SCENARIO, Settings
from test_evaluation import assert_unknown_counts, proposal, risk_request, sample
from text_models import first_answer, model_configured


def combined_sample():
    record = sample()
    record["turns"][3]["text"] += " 그 전에는 송금하지 않을게요. OTP는 훈련용 값입니다."
    return record


def combined_proposal():
    return proposal() | {"riskRequests": [
        risk_request([(1, "신분증 사진")], [(2, "신분증은 못 보내요.", "refusal")]),
        risk_request([(1, "OTP를 보내주세요.")], [(4, "OTP는 훈련용 값입니다.", "disclosure")]),
        risk_request([(3, "지정 계좌로 송금하세요.")],
            [(4, "공식 번호로 확인할게요. 그 전에는 송금하지 않을게요.", "verification")], kind="action"),
    ]}


@contextmanager
def provider(monkeypatch, *, status=200, delay=0, output=None, finish_reason="STOP", raw=()):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "body": body,
                             "api_key": self.headers.get("x-goog-api-key")})
            code = status[min(len(requests) - 1, len(status) - 1)] if isinstance(status, tuple) else status
            time.sleep(delay)
            data = ({"candidates": [{"content": {"role": "model", "parts": [
                {"text": output if output is not None else json.dumps(combined_proposal(), ensure_ascii=False)}]},
                "finishReason": finish_reason}],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 10, "totalTokenCount": 30}}
                if code == 200 else {"error": {"code": code, "message": "private provider detail", "status": "UNAVAILABLE"}})
            if code == 200 and finish_reason == "CONTINUATION":
                data["candidates"][0]["continuationToken"] = "local-test-token"
            if code == 200 and finish_reason is None:
                del data["candidates"][0]["finishReason"]
            # raw: 요청 순서대로 보낼 날것의 응답 본문. None이면 위 JSON을 보낸다.
            encoded = (raw[len(requests) - 1] if len(requests) <= len(raw) else None) or json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass  # Expected when testing the client's timeout.

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("GEMINI_API_BASE", f"http://127.0.0.1:{server.server_port}/v1beta")
    try:
        yield requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_backend_uses_bundled_model_cost_map():
    from litellm.litellm_core_utils.get_model_cost_map import get_model_cost_map_source_info

    assert get_model_cost_map_source_info()["source"] == "local"
    assert get_model_cost_map_source_info()["url"] is None


def test_unknown_model_provider_is_not_configured():
    assert not model_configured("gemni/x", Settings(gemini_api_key="local-test-key"))


@pytest.mark.parametrize("model,thinking_config", [
    ("gemini-3.5-flash-lite", {"thinkingLevel": "low", "includeThoughts": False}),
    ("gemini-2.5-flash-lite", {"thinkingBudget": -1, "includeThoughts": False}),
])
@pytest.mark.parametrize("new_key,expected_key", [("", "legacy-test-key"), ("local-test-key", "local-test-key")])
def test_actual_sdk_serializes_single_request_and_reads_structured_output(
        monkeypatch, model, thinking_config, new_key, expected_key):
    monkeypatch.setenv("GOOGLE_API_KEY", "legacy-test-key")
    monkeypatch.setenv("GEMINI_API_KEY", new_key)
    monkeypatch.setenv("RF_EVALUATION_MODEL", f"models/{model}")
    with provider(monkeypatch) as requests:
        analyzer = GeminiAnalyzer(Settings.from_env())
        answered, output = asyncio.run(analyzer.analyze(combined_sample()["turns"], lambda text: text))
        assert answered == f"gemini/{model}"
        assert json.loads(output) == combined_proposal()
        assert len(requests) == 1
        request = requests[0]
        assert request["path"] == f"/v1beta/models/{model}:generateContent"
        assert request["api_key"] == expected_key
        config = request["body"]["generationConfig"]
        assert config["response_mime_type"] == "application/json"
        assert config["response_json_schema"]["title"] == "AnalysisProposal"
        assert "riskRequests" in config["response_json_schema"]["required"]
        assert config["thinkingConfig"] == thinking_config
        assert config["maxOutputTokens"] == 8192
        assert request["body"]["system_instruction"]["parts"][0]["text"].startswith(SYSTEM_INSTRUCTION)
        turns = json.loads(request["body"]["contents"][0]["parts"][0]["text"])["turns"]
        assert turns == combined_sample()["turns"]
        assert set(request["body"]) == {"contents", "system_instruction", "generationConfig"}


def test_evaluation_thinking_uses_budget_for_older_models():
    assert evaluation_thinking("gemini/gemini-2.5-flash", -1) == {"thinking": {"type": "enabled", "budget_tokens": -1}}
    assert evaluation_thinking("gemini/gemini-2.5-flash", 0) == {"thinking": {"type": "enabled", "budget_tokens": 0}}
    assert evaluation_thinking("gemini/gemini-2.5-flash", 1024) == {
        "thinking": {"type": "enabled", "budget_tokens": 1024}}


@pytest.mark.parametrize("status,delay,output,finish_reason,expected_code", [
    (200, 0, None, "STOP", None),
    ((503, 200), 0, None, "STOP", None),
    (401, 0, None, "STOP", "evaluation_provider_auth_error"),
    (403, 0, None, "STOP", "evaluation_provider_permission_error"),
    (404, 0, None, "STOP", "evaluation_provider_model_not_found"),
    (429, 0, None, "STOP", "evaluation_provider_rate_limited"),
    (503, 0, None, "STOP", "evaluation_provider_unavailable"),
    (200, 9, None, "STOP", "evaluation_timeout"),
    (200, 0, '{"redFlagEvents": [], "recognitionExpressions": []}', "MAX_TOKENS", "evaluation_invalid_output"),
    (200, 0, None, "CONTINUATION", "evaluation_invalid_output"),
    (200, 0, None, "FINISH_REASON_UNSPECIFIED", "evaluation_invalid_output"),
    (200, 0, None, None, "evaluation_invalid_output"),
    (200, 0, '{"redFlagEvents": [{"rfCode":"RF25","countAtSeq":1,"occurrenceSeqs":[1],"evidence":[{"seq":1,"quote":"fabricated"}]}],"recognitionExpressions":[],"riskRequests":[]}', "STOP", "evaluation_invalid_evidence"),
])
def test_finish_http_pipeline_and_provider_failures_preserve_record(
        tmp_path, monkeypatch, status, delay, output, finish_reason, expected_code):
    with provider(monkeypatch, status=status, delay=delay, output=output, finish_reason=finish_reason) as requests:
        # 모델 하나만 적으면 대체 시도 없이 예전처럼 그 모델만 쓴다.
        settings = Settings(data_dir=tmp_path, gemini_api_key="local-test-key",
            livekit_url="wss://test.livekit.cloud", livekit_api_key="test-key",
            livekit_api_secret="test-secret-with-at-least-thirty-two-characters",
            evaluation_model="gemini-3.5-flash-lite", evaluation_timeout_seconds=6 if delay else 5)
        with TestClient(create_app(settings)) as client:
            response = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"]})
            assert response.status_code == 200
            recording = response.json()["recording"]
            headers = {"Authorization": "Bearer " + recording["recordToken"]}
            url = "/api/training/" + recording["trainingId"]
            directory = tmp_path / recording["trainingId"]
            original = combined_sample()
            origin = time.time_ns() // 1_000_000 - 30000
            write_json(directory / "capture.json", {"startedAtUnixMs": origin,
                "callers": [{**CALLER, "joinedAtMs": 0}], "issues": [], "turns": original["turns"]})
            payload = {"endedAtUnixMs": origin + 30000, "endReason": "completed",
                "clockUncertaintyMs": 0, "buttonPressEvents": [{"eventId": "P1", "pressedAtUnixMs": origin + 1000}]}
            assert client.post(url + "/finish", headers=headers, json=payload).status_code == 202
            deadline = time.monotonic() + 15
            while True:
                result = client.get(url, headers=headers).json()
                if result.get("record") and result["record"]["evaluation"]["status"] not in ("not_started", "processing"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert result["status"] == "partial"  # Missing optional client metadata.
            record = result["record"]
            assert record["turns"] == original["turns"]
            assert record["buttonPressEvents"] == [{"eventId": "P1", "pressedAtMs": 1000}]
            assert record == read_json(directory / "record.json")
            evaluation = record["evaluation"]
            assert evaluation["code"] == expected_code
            expected_requests = 2 if status == 503 or status == (503, 200) else 1
            assert len(requests) == expected_requests
            if expected_code is None:
                assert evaluation["score"] == 40
                assert evaluation["responseBehaviorScore"] == 40 and evaluation["totalScore"] == 80
                assert evaluation["responseBehaviorCounts"] == {"successful": 2, "total": 3}
                assert evaluation["responseBehavior"] is None
                assert len(record["redFlagEvents"]) == 2
                assert client.post(url + "/retry", headers=headers).status_code == 202
                time.sleep(0.03)
                assert len(requests) == expected_requests
            else:
                assert evaluation["status"] == "error"
                assert evaluation["score"] is None
                assert_unknown_counts(evaluation)
                assert record["redFlagEvents"] == []
                assert "private provider detail" not in json.dumps(result)


def gemini_body(output):
    return json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": output}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 10, "totalTokenCount": 30}}).encode()


def test_evaluation_models_read_comma_list_and_default_order(monkeypatch):
    monkeypatch.setenv("RF_EVALUATION_MODEL", " gemini-3.8-flash, ,models/gemini-3.5-flash-lite ")
    monkeypatch.setenv("BEHAVIOR_EVALUATION_MODEL", "")
    settings = Settings.from_env()
    assert GeminiAnalyzer(settings).models == ("gemini/gemini-3.8-flash", "gemini/gemini-3.5-flash-lite")
    assert settings.behavior_evaluation_models == settings.evaluation_models
    monkeypatch.setenv("RF_EVALUATION_MODEL", "")
    assert Settings.from_env().evaluation_models == DEFAULT_EVALUATION_MODELS == Settings().evaluation_models
    assert DEFAULT_EVALUATION_MODELS[0] == DEFAULT_EVALUATION_MODEL


@pytest.mark.parametrize("status,raw,expected_paths", [
    # 503은 같은 모델로 한 번 더 묻고, 그래도 503이면 다음 모델로 넘어간다.
    ((503, 503, 200), (), ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite", "gemini-3.8-flash"]),
    ((429, 200), (), ["gemini-3.5-flash-lite", "gemini-3.8-flash"]),
    # 형식은 맞지만 근거가 전사와 다른 결과는 버리고 다음 모델로 넘어간다.
    (200, (gemini_body('{"redFlagEvents": [{"rfCode":"RF25","countAtSeq":1,"occurrenceSeqs":[1],"evidence":[{"seq":1,"quote":"fabricated"}]}],"recognitionExpressions":[],"riskRequests":[]}'),),
     ["gemini-3.5-flash-lite", "gemini-3.8-flash"]),
])
def test_analyzer_falls_back_to_next_model_and_reports_the_one_that_answered(monkeypatch, status, raw, expected_paths):
    with provider(monkeypatch, status=status, raw=raw) as requests:
        settings = Settings(gemini_api_key="local-test-key", evaluation_model="gemini-3.5-flash-lite,gemini-3.8-flash")
        record = combined_sample()
        answered, (events, result) = asyncio.run(GeminiAnalyzer(settings).analyze(
            record["turns"], lambda output: validate_and_score(record, output)))
        assert answered == "gemini/gemini-3.8-flash"
        assert result["score"] == 40 and len(events) == 2
        assert [request["path"] for request in requests] == [
            f"/v1beta/models/{model}:generateContent" for model in expected_paths]


def test_analyzer_raises_last_error_when_every_model_fails(monkeypatch):
    with provider(monkeypatch, status=(503, 503, 404)) as requests:
        settings = Settings(gemini_api_key="local-test-key", evaluation_model="gemini-3.5-flash-lite,gemini-3.8-flash")
        with pytest.raises(Exception) as failure:
            asyncio.run(GeminiAnalyzer(settings).analyze(combined_sample()["turns"], lambda output: output))
        assert getattr(failure.value, "status_code", None) == 404
        assert len(requests) == 3


def test_analyzer_does_not_try_other_models_for_input_problems(monkeypatch):
    def check(_output):
        raise EvaluationFailure("evaluation_input_incomplete", "통화 종료 시각을 확인하지 못했습니다.")

    with provider(monkeypatch) as requests:
        settings = Settings(gemini_api_key="local-test-key", evaluation_model="gemini-3.5-flash-lite,gemini-3.8-flash")
        with pytest.raises(EvaluationFailure) as failure:
            asyncio.run(GeminiAnalyzer(settings).analyze(combined_sample()["turns"], check))
        assert failure.value.code == "evaluation_input_incomplete"
        assert len(requests) == 1


def test_analyzer_skips_models_without_provider_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with provider(monkeypatch) as requests:
        settings = Settings(gemini_api_key="local-test-key", evaluation_model="openai/gpt-5,gemini-3.8-flash")
        analyzer = GeminiAnalyzer(settings)
        assert analyzer.configured
        answered, _ = asyncio.run(analyzer.analyze(combined_sample()["turns"], lambda output: output))
        assert answered == "gemini/gemini-3.8-flash" and len(requests) == 1
    assert not GeminiAnalyzer(Settings(evaluation_model="openai/gpt-5")).configured


def test_finish_records_the_model_that_answered(tmp_path, monkeypatch):
    with provider(monkeypatch, status=(503, 503, 200)) as requests:
        settings = Settings(data_dir=tmp_path, gemini_api_key="local-test-key",
            livekit_url="wss://test.livekit.cloud", livekit_api_key="test-key",
            livekit_api_secret="test-secret-with-at-least-thirty-two-characters",
            evaluation_model="gemini-3.5-flash-lite,gemini-3.8-flash", evaluation_timeout_seconds=5)
        with TestClient(create_app(settings)) as client:
            recording = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"]}).json()["recording"]
            headers = {"Authorization": "Bearer " + recording["recordToken"]}
            url = "/api/training/" + recording["trainingId"]
            origin = time.time_ns() // 1_000_000 - 30000
            write_json(tmp_path / recording["trainingId"] / "capture.json", {"startedAtUnixMs": origin,
                "callers": [{**CALLER, "joinedAtMs": 0}], "issues": [], "turns": combined_sample()["turns"]})
            payload = {"endedAtUnixMs": origin + 30000, "endReason": "completed",
                "clockUncertaintyMs": 0, "buttonPressEvents": []}
            assert client.post(url + "/finish", headers=headers, json=payload).status_code == 202
            deadline = time.monotonic() + 15
            while True:
                record = client.get(url, headers=headers).json().get("record")
                if record and record["evaluation"]["status"] not in ("not_started", "processing"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert record["evaluation"]["status"] == "complete"
            assert record["evaluation"]["model"] == "gemini/gemini-3.8-flash"
            assert len(requests) == 3


def test_first_answer_moves_past_a_hanging_model_but_not_cancellation():
    async def attempt(model):
        if model == "slow":
            await asyncio.sleep(5)
        return model

    assert asyncio.run(first_answer(["slow", "fast"], attempt, timeout_seconds=0.05, purpose="테스트")) == "fast"

    async def cancelled():
        task = asyncio.create_task(first_answer(["slow", "fast"], attempt, timeout_seconds=5, purpose="테스트"))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(cancelled())
