"""Real SDK -> local stand-in -> actual API and saved JSON. No live Gemini."""
import asyncio
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from behavior_samples import behavior_record, successful_proposal
from evaluation import EvaluationFailure
from record_store import read_json, write_json
from response_behavior import GeminiBehaviorAnalyzer, SYSTEM_INSTRUCTION, prepare_behavior_input
from scenario_quality import caller_turn_seqs, select_record
from server import create_app
from settings import CALLER, SCENARIO, Settings
from test_evaluation import risk_request


@contextmanager
def behavior_provider(monkeypatch, *, behavior_status=200, delay=0, behavior_output=None, finish_reason="STOP"):
    requests = []
    original = behavior_record()
    rf_output = {"redFlagEvents": [{key: event[key] for key in ("rfCode", "occurrenceSeqs", "evidence")}
        | {"countAtSeq": event["confirmedAtSeq"]} for event in original["redFlagEvents"]],
        "recognitionExpressions": [{"seq": seq, "quote": original["turns"][seq-1]["text"], "kind": "refusal"} for seq in (2, 4)],
        "riskRequests": [risk_request([(1, "문자로 온 금융 OTP를 저에게 알려주세요.")], [(2, "OTP는 못 알려드려요.", "refusal")]),
                         risk_request([(3, "지정 계좌로 송금하세요.")], [(4, "송금은 안 해요.", "refusal")], kind="action")]}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            payload = json.loads(body["contents"][0]["parts"][0]["text"])
            behavior = "candidateRequests" in payload
            requests.append({"behavior": behavior, "body": body, "payload": payload})
            if behavior:
                time.sleep(delay)
            status = behavior_status if behavior else 200
            output = (behavior_output if behavior_output is not None else successful_proposal()) if behavior else rf_output
            text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
            response = ({"candidates": [{"content": {"role": "model", "parts": [{"text": text}]},
                "finishReason": finish_reason if behavior else "STOP"}],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 10, "totalTokenCount": 30}}
                if status == 200 else {"error": {"code": status, "status": "UNAVAILABLE", "message": "private-provider-detail"}})
            encoded = json.dumps(response).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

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


def test_behavior_actual_sdk_schema_and_single_request(monkeypatch):
    with behavior_provider(monkeypatch) as requests:
        turns, candidates = prepare_behavior_input(behavior_record())
        analyzer = GeminiBehaviorAnalyzer(Settings(gemini_api_key="local-test-only"))
        answered, output = asyncio.run(analyzer.analyze(turns, candidates, lambda text: text))
        assert answered == "gemini/gemini-3.5-flash-lite"
        assert json.loads(output) == successful_proposal()
        assert len(requests) == 1 and requests[0]["behavior"]
        config = requests[0]["body"]["generationConfig"]
        assert config["response_mime_type"] == "application/json"
        assert config["response_json_schema"]["title"] == "BehaviorAnalysisProposal"
        assert config["maxOutputTokens"] == 32768
        assert requests[0]["body"]["system_instruction"]["parts"][0]["text"].startswith(SYSTEM_INSTRUCTION)
        assert requests[0]["payload"]["turns"] == turns
        assert set(requests[0]["payload"]["candidateRequests"]) == {"1", "3"}


def test_behavior_rejects_malformed_finish_reason(monkeypatch):
    with behavior_provider(monkeypatch, finish_reason="MALFORMED_RESPONSE") as requests:
        turns, candidates = prepare_behavior_input(behavior_record())
        analyzer = GeminiBehaviorAnalyzer(Settings(gemini_api_key="local-test-only", evaluation_model="gemini-3.5-flash-lite"))
        with pytest.raises(EvaluationFailure) as failure:
            asyncio.run(analyzer.analyze(turns, candidates, lambda text: text))
        assert failure.value.code == "behavior_invalid_output"
        assert len(requests) == 1


@pytest.mark.parametrize("end_reason", ["completed", "trainee_hangup"])
def test_finish_persists_both_scores_with_one_provider_call(tmp_path, monkeypatch, end_reason):
    with behavior_provider(monkeypatch, behavior_status=503) as requests:
        settings = Settings(data_dir=tmp_path, gemini_api_key="local-test-only",
            livekit_url="wss://test.livekit.cloud", livekit_api_key="local-key",
            livekit_api_secret="local-secret-with-at-least-thirty-two-characters",
            evaluation_timeout_seconds=5)
        with TestClient(create_app(settings)) as client:
            access = client.post("/api/livekit/token", json={"scenarioId": SCENARIO["scenarioId"],
                "client": {"appVersion": "test", "buildType": "dev", "platform": "web"}}).json()["recording"]
            headers = {"Authorization": "Bearer " + access["recordToken"]}
            url = "/api/training/" + access["trainingId"]
            directory = tmp_path / access["trainingId"]
            original = behavior_record()
            origin = time.time_ns() // 1_000_000 - 30000
            write_json(directory / "capture.json", {"startedAtUnixMs": origin, "callers": [{**CALLER, "joinedAtMs": 0}],
                "issues": [], "turns": original["turns"]})
            finish = {"endedAtUnixMs": origin+30000, "endReason": end_reason, "clockUncertaintyMs": 0,
                "buttonPressEvents": []}
            assert client.post(url + "/finish", headers=headers, json=finish).status_code == 202
            deadline = time.monotonic() + 20
            while True:
                result = client.get(url, headers=headers).json()
                record = result.get("record")
                if record and record["evaluation"]["status"] not in ("not_started", "processing"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.01)
            evaluation = record["evaluation"]
            assert evaluation["score"] == 40 and evaluation["ruleVersion"] == "rf-v4"
            assert evaluation["responseBehaviorScore"] == 60 and evaluation["totalScore"] == 100
            assert evaluation["responseBehavior"] is None
            assert record["call"]["endReason"] == end_reason
            assert record["turns"] == original["turns"]
            assert record == read_json(directory / "record.json")
            assert [request["behavior"] for request in requests] == [False]
            assert caller_turn_seqs(select_record(record)) == [1, 3, 5]
            assert client.post(url + "/retry", headers=headers).status_code == 202
            time.sleep(0.03)
            assert len(requests) == 1


def test_behavior_tries_each_listed_model_once(monkeypatch):
    with behavior_provider(monkeypatch, behavior_status=503) as requests:
        turns, candidates = prepare_behavior_input(behavior_record())
        settings = Settings(gemini_api_key="local-test-only", behavior_evaluation_model="gemini-3.5-flash-lite, gemini-3.8-flash")
        with pytest.raises(Exception) as failure:
            asyncio.run(GeminiBehaviorAnalyzer(settings).analyze(turns, candidates, lambda text: text))
        assert getattr(failure.value, "status_code", None) == 503
        assert [request["body"] is not None for request in requests] == [True, True]
    with behavior_provider(monkeypatch) as requests:
        answered, _ = asyncio.run(GeminiBehaviorAnalyzer(settings).analyze(turns, candidates, lambda text: text))
        assert answered == "gemini/gemini-3.5-flash-lite" and len(requests) == 1
