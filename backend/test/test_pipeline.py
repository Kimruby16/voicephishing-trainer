"""Local integration evidence; Gemini messages are SDK-typed fixtures, not live calls."""
import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx

from livekit import rtc
from livekit.agents import llm
from livekit.agents.vad import VADEventType
from livekit.plugins import silero

from record_store import read_json, unix_ms
from training_capture import TrainingCapture


class Session(rtc.EventEmitter):
    async def aclose(self):
        pass


def test_real_vad_processes_silent_pcm_without_transcribing_or_inventing_speech():
    async def check():
        stream = silero.VAD.load(force_cpu=True).stream()

        async def collect():
            return [event.type async for event in stream]

        task = asyncio.create_task(collect())
        try:
            for _ in range(100):
                stream.push_frame(rtc.AudioFrame(data=b"\x00" * 640, sample_rate=16000,
                    num_channels=1, samples_per_channel=320))
            stream.end_input()
            events = await asyncio.wait_for(task, timeout=10)
            assert VADEventType.INFERENCE_DONE in events
            assert VADEventType.START_OF_SPEECH not in events
            assert VADEventType.END_OF_SPEECH not in events
        finally:
            await stream.aclose()
    asyncio.run(check())


def test_uvicorn_socket_sdk_transcripts_and_durable_v4_json(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    environment = {**os.environ, "TRAINING_DATA_DIR": str(tmp_path),
        "LIVEKIT_URL": "wss://test.livekit.cloud", "LIVEKIT_API_KEY": "test-key",
        "LIVEKIT_API_SECRET": "test-secret-with-at-least-thirty-two-characters"}
    child = subprocess.Popen([sys.executable, "-m", "uvicorn", "server:create_app", "--factory",
        "--host", "127.0.0.1", "--port", str(port), "--log-level", "error", "--no-access-log"],
        cwd=backend, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3) as client:
            deadline = time.monotonic() + 20
            while True:
                try:
                    if client.get("/api/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                assert child.poll() is None, "API process exited during startup"
                assert time.monotonic() < deadline, "API startup timed out"
                time.sleep(0.05)
            response = client.post("/api/livekit/token", json={"scenarioId": "scenario-prosecutor-01",
                "userId": str(uuid4()), "client": {"appVersion": "test", "platform": "web", "buildType": "dev"}})
            assert response.status_code == 200
            recording = response.json()["recording"]
            directory = tmp_path / recording["trainingId"]

            async def collect_transcripts():
                capture = TrainingCapture(directory, SimpleNamespace(on=lambda *_: None, off=lambda *_: None),
                    SimpleNamespace(identity="trainee", track_publications={}), SimpleNamespace())
                session = Session()
                capture.attach_session(session)
                origin = capture.started_at_ms
                session.emit("conversation_item_added", SimpleNamespace(item=llm.ChatMessage(
                    role="assistant", content=["검증용 발신자 원문"], metrics={
                        "started_speaking_at": origin / 1000 + 0.01,
                        "stopped_speaking_at": origin / 1000 + 0.1})))
                capture.speech = [{"startMs": 80, "endMs": 150}]
                await asyncio.sleep(0.18)
                session.emit("user_input_transcribed", SimpleNamespace(item_id="U1", transcript="공식 번호로", is_final=False))
                session.emit("user_input_transcribed", SimpleNamespace(item_id="U1", transcript="공식 번호로 확인하겠습니다.", is_final=True))
                await capture.finish(session)
                return origin

            origin = asyncio.run(collect_transcripts())
            headers = {"Authorization": "Bearer " + recording["recordToken"]}
            url = "/api/training/" + recording["trainingId"]
            accepted = client.post(url + "/finish", headers=headers, json={"endReason": "trainee_hangup",
                "endedAtUnixMs": unix_ms(), "clockUncertaintyMs": 0,
                "buttonPressEvents": [{"eventId": "P1", "pressedAtUnixMs": origin + 120}]})
            assert accepted.status_code == 202
            for _ in range(100):
                saved = client.get(url, headers=headers).json()
                if saved["status"] in {"saved", "partial", "error"}:
                    break
                time.sleep(0.01)
            assert saved["status"] == "saved"
            record = saved["record"]
            assert record == read_json(directory / "record.json")
            assert record["schemaVersion"] == 4
            assert [turn["speaker"] for turn in record["turns"]] == ["C1", "trainee"]
            assert record["turns"][1]["text"] == "공식 번호로 확인하겠습니다."
            assert record["turns"][1]["startMs"] == 80
            assert record["buttonPressEvents"] == [{"eventId": "P1", "pressedAtMs": 120}]
            assert record["redFlagEvents"] == []
            assert record["capture"]["traineeTranscript"] == "gemini-live-input"
            assert not list(directory.glob("*.wav"))
    finally:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
