"""Real SDK -> local HTTP provider -> real API/storage. No external Gemini calls."""
import asyncio
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from google import genai

from evaluation import GeminiAnalyzer, SYSTEM_INSTRUCTION, evaluation_thinking
from record_store import read_json, write_json
from server import create_app
from settings import CALLER, SCENARIO, Settings
from test_evaluation import assert_unknown_counts, proposal, sample


@contextmanager
def provider(monkeypatch, *, status=200, delay=0, output=None, finish_reason="STOP", raw=()):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "body": body})
            code = status[min(len(requests) - 1, len(status) - 1)] if isinstance(status, tuple) else status
            time.sleep(delay)
            data = ({"candidates": [{"content": {"role": "model", "parts": [
                {"text": output if output is not None else json.dumps(proposal(), ensure_ascii=False)}]},
                "finishReason": finish_reason}]}
                if code == 200 else {"error": {"code": code, "message": "private provider detail", "status": "UNAVAILABLE"}})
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
    real_client = genai.Client

    def client_for_local_provider(**kwargs):
        kwargs["http_options"].base_url = f"http://127.0.0.1:{server.server_port}"
        # Keep request serialization and HTTP error handling in the actual SDK.
        assert kwargs["http_options"].api_version == "v1beta"
        return real_client(**kwargs)

    monkeypatch.setattr("evaluation.genai.Client", client_for_local_provider)
    try:
        yield requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_actual_sdk_serializes_single_request_and_reads_structured_output(monkeypatch):
    with provider(monkeypatch) as requests:
        analyzer = GeminiAnalyzer(Settings(google_api_key="local-test-key"))
        output = asyncio.run(analyzer.analyze(sample()["turns"]))
        assert json.loads(output) == proposal()
        assert len(requests) == 1
        request = requests[0]
        assert request["path"] == "/v1beta/models/gemini-3.5-flash-lite:generateContent"
        config = request["body"]["generationConfig"]
        assert config["responseMimeType"] == "application/json"
        assert "responseJsonSchema" in config
        thinking = config["thinkingConfig"]
        assert thinking.get("thinkingLevel", thinking.get("thinking_level")) == "LOW"
        assert evaluation_thinking("gemini-2.5-flash", -1).thinking_budget == -1
        assert request["body"]["systemInstruction"]["parts"][0]["text"].startswith(SYSTEM_INSTRUCTION)
        turns = json.loads(request["body"]["contents"][0]["parts"][0]["text"])["turns"]
        assert turns == sample()["turns"]
        assert set(request["body"]) <= {"contents", "systemInstruction", "generationConfig"}


@pytest.mark.parametrize("status,delay,output,finish_reason,expected_code", [
    (200, 0, None, "STOP", None),
    ((503, 200), 0, None, "STOP", None),
    (503, 0, None, "STOP", "evaluation_provider_unavailable"),
    (200, 9, None, "STOP", "evaluation_timeout"),
    (200, 0, '{"redFlagEvents": [], "recognitionExpressions": []}', "MAX_TOKENS", "evaluation_invalid_output"),
    (200, 0, '{"redFlagEvents": [{"rfCode":"RF25","countAtSeq":1,"occurrenceSeqs":[1],"evidence":[{"seq":1,"quote":"fabricated"}]}],"recognitionExpressions":[]}', "STOP", "evaluation_invalid_evidence"),
])
def test_finish_http_pipeline_and_provider_failures_preserve_record(
        tmp_path, monkeypatch, status, delay, output, finish_reason, expected_code):
    with provider(monkeypatch, status=status, delay=delay, output=output, finish_reason=finish_reason) as requests:
        settings = Settings(data_dir=tmp_path, google_api_key="local-test-key",
            livekit_url="wss://test.livekit.cloud", livekit_api_key="test-key",
            livekit_api_secret="test-secret-with-at-least-thirty-two-characters",
            evaluation_timeout_seconds=6 if delay else 5)
        with TestClient(create_app(settings)) as client:
            response = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"]})
            assert response.status_code == 200
            recording = response.json()["recording"]
            headers = {"Authorization": "Bearer " + recording["recordToken"]}
            url = "/api/training/" + recording["trainingId"]
            directory = tmp_path / recording["trainingId"]
            original = sample()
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
                assert evaluation["responseBehaviorScore"] == 60 and evaluation["totalScore"] == 100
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
