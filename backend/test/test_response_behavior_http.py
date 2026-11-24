"""Real SDK -> local stand-in -> actual API and saved JSON. No live Gemini."""
import asyncio
import copy
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from google import genai

from behavior_samples import behavior_record, successful_proposal
from record_store import read_json, write_json
from response_behavior import GeminiBehaviorAnalyzer, SYSTEM_INSTRUCTION, prepare_behavior_input
from server import create_app
from settings import CALLER, SCENARIO, Settings


@contextmanager
def behavior_provider(monkeypatch, *, behavior_status=200, delay=0, behavior_output=None, finish_reason="STOP"):
    requests = []
    original = behavior_record()
    rf_output = {"redFlagEvents": [{key: event[key] for key in ("rfCode", "occurrenceSeqs", "evidence")}
        | {"countAtSeq": event["confirmedAtSeq"]} for event in original["redFlagEvents"]],
        "recognitionExpressions": [{"seq": seq, "quote": original["turns"][seq-1]["text"], "kind": "refusal"} for seq in (2, 4)]}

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
                "finishReason": finish_reason if behavior else "STOP"}]}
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
    real_client = genai.Client

    def local_client(**kwargs):
        kwargs["http_options"].base_url = f"http://127.0.0.1:{server.server_port}"
        assert kwargs["http_options"].api_version == "v1beta"
        return real_client(**kwargs)

    monkeypatch.setattr("response_behavior.genai.Client", local_client)
    try:
        yield requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_behavior_actual_sdk_schema_and_single_request(monkeypatch):
    with behavior_provider(monkeypatch) as requests:
        turns, candidates = prepare_behavior_input(behavior_record())
        analyzer = GeminiBehaviorAnalyzer(Settings(google_api_key="local-test-only"))
        output = asyncio.run(analyzer.analyze(turns, candidates))
        assert json.loads(output) == successful_proposal()
        assert len(requests) == 1 and requests[0]["behavior"]
        config = requests[0]["body"]["generationConfig"]
        assert config["responseMimeType"] == "application/json"
        assert config["responseJsonSchema"]["title"] == "BehaviorAnalysisProposal"
        assert requests[0]["body"]["systemInstruction"]["parts"][0]["text"].startswith(SYSTEM_INSTRUCTION)
        assert requests[0]["payload"]["turns"] == turns
        assert set(requests[0]["payload"]["candidateRequests"]) == {"1", "3"}


@pytest.mark.parametrize("failure", [None, "503", "timeout", "truncated", "bad_quote"])
def test_finish_to_both_real_sdk_calls_and_persisted_scores(tmp_path, monkeypatch, failure):
    output = copy.deepcopy(successful_proposal())
    if failure == "bad_quote":
        output["traineeAssessments"][0]["refusals"][0]["quote"] = "원문에 없는 거절"
    with behavior_provider(monkeypatch, behavior_status=503 if failure == "503" else 200,
            delay=9 if failure == "timeout" else 0, behavior_output=output,
            finish_reason="MAX_TOKENS" if failure == "truncated" else "STOP") as requests:
        settings = Settings(data_dir=tmp_path, google_api_key="local-test-only",
            livekit_url="wss://test.livekit.cloud", livekit_api_key="local-key",
            livekit_api_secret="local-secret-with-at-least-thirty-two-characters",
            evaluation_timeout_seconds=5, behavior_evaluation_timeout_seconds=6 if failure == "timeout" else 5)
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
            finish = {"endedAtUnixMs": origin+30000, "endReason": "trainee_hangup", "clockUncertaintyMs": 0,
                "buttonPressEvents": []}
            assert client.post(url + "/finish", headers=headers, json=finish).status_code == 202
            deadline = time.monotonic() + 20
            while True:
                result = client.get(url, headers=headers).json()
                record = result.get("record")
                behavior = record and record["evaluation"].get("responseBehavior")
                if behavior and behavior["status"] not in ("not_started", "processing"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.01)
            evaluation = record["evaluation"]
            assert evaluation["score"] == 40 and evaluation["ruleVersion"] == "rf-v3"
            assert record["turns"] == original["turns"]
            assert record == read_json(directory / "record.json")
            assert len(requests) == 2
            assert [request["behavior"] for request in requests] == [False, True]
            if failure is None:
                assert behavior["score"] == evaluation["responseBehaviorScore"] == 60
                assert evaluation["totalScore"] == 100
                assert client.post(url + "/retry", headers=headers).status_code == 202
                time.sleep(0.03)
                assert len(requests) == 2
            else:
                expected = {"503": "behavior_provider_error", "timeout": "behavior_timeout",
                            "truncated": "behavior_invalid_output", "bad_quote": "behavior_invalid_evidence"}[failure]
                assert behavior["code"] == expected
                assert evaluation["responseBehaviorScore"] is evaluation["totalScore"] is None
                assert behavior["refusalEvaluation"]["totalEligibleUtterances"] is None
                assert "private-provider-detail" not in json.dumps(result)
