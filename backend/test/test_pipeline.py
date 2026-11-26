"""Local integration evidence; Gemini messages are SDK-typed fixtures, not live calls."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from livekit import rtc
from livekit.agents import CloseReason, llm
from livekit.agents.beta.tools import end_call
from livekit.agents.vad import VADEventType
from livekit.plugins import silero

from live_connection import LiveConnectionStore
from models import ConnectionRequest
from record_store import RecordStore, read_json, unix_ms
from settings import SCENARIO, Settings
from training_capture import TrainingCapture


class Session(rtc.EventEmitter):
    async def aclose(self):
        pass


@pytest.mark.parametrize("trigger", ["tool_close", "tool_timeout", "farewell", "time_limit", "session_error"])
def test_agent_end_can_be_read_when_livekit_signal_is_lost(tmp_path, monkeypatch, trigger):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    import agent

    async def check():
        settings = Settings(data_dir=tmp_path)
        records = RecordStore(settings)
        training_id, _ = await records.create(ConnectionRequest(scenarioId=SCENARIO["scenarioId"]),
                                              agent.ScenarioStore(settings).get(SCENARIO["scenarioId"]))
        directory = records.directory(training_id)
        shutdown = asyncio.Event()
        callbacks, published = [], []

        async def publish_data(_payload, **options):
            assert (directory / "capture.json").is_file()
            published.append((options["topic"], read_json(directory / "connection.json")["endReason"]))
            raise ConnectionError("agent has already left the room")

        class CallSession(Session):
            async def start(self, *, room, agent):
                self.current_agent = agent
                self.output = SimpleNamespace(audio=None)

            def shutdown(self):
                self.emit("close", SimpleNamespace(reason=CloseReason.USER_INITIATED))

            def interrupt(self):
                pass

            def generate_reply(self, **_options):
                return SimpleNamespace(wait_for_playout=AsyncMock())

        session = CallSession()
        room = rtc.EventEmitter()
        room.local_participant = SimpleNamespace(publish_data=publish_data)
        ctx = SimpleNamespace(
            job=SimpleNamespace(metadata=json.dumps({"trainingId": training_id, "scenarioId": SCENARIO["scenarioId"]})),
            proc=SimpleNamespace(userdata={"vad": None}), room=room, connect=AsyncMock(),
            wait_for_participant=AsyncMock(return_value=SimpleNamespace(identity="trainee", track_publications={})),
            add_shutdown_callback=callbacks.append, shutdown=lambda **_options: shutdown.set(),
        )
        monkeypatch.setattr(agent.Settings, "from_env", lambda: settings)
        monkeypatch.setattr(agent, "AgentSession", lambda **_options: session)
        monkeypatch.setattr(agent, "RecoveringRealtimeModel", lambda *_args, **_options: None)
        monkeypatch.setattr(end_call, "get_job_context", lambda: ctx)
        monkeypatch.setattr(agent, "GOODBYE_TIMEOUT_SECONDS", 0.03)
        if trigger == "time_limit":
            monkeypatch.setattr(agent, "MAX_CALL_SECONDS", 0)
        await agent.training_call(ctx)

        if trigger in ("tool_close", "tool_timeout"):
            monkeypatch.setattr(session.current_agent, "_get_activity_or_raise", lambda: SimpleNamespace(llm=None, realtime_llm_session=None))
            speech_callbacks = []
            speech = SimpleNamespace(add_done_callback=speech_callbacks.append)
            tool = session.current_agent.tools[0].tools[0]
            await tool(SimpleNamespace(session=session, speech_handle=speech))
            if trigger == "tool_close":
                speech_callbacks[0](speech)
        elif trigger == "farewell":
            session.emit("conversation_item_added", SimpleNamespace(item=llm.ChatMessage(
                role="assistant", content=["이만 마치겠습니다."])))
            session.emit("conversation_item_added", SimpleNamespace(item=llm.ChatMessage(
                role="assistant", content=["이만 마치겠습니다."])))
        elif trigger == "session_error":
            session.emit("close", SimpleNamespace(reason=CloseReason.ERROR))

        await asyncio.wait_for(shutdown.wait(), timeout=2)
        for callback in callbacks:
            await callback()
        status = await LiveConnectionStore(records).status(training_id, read_json(directory / "session.json"))
        assert status["status"] == "ended"
        assert status["endReason"] == (None if trigger == "session_error" else "completed")
        assert published == ([] if trigger == "session_error" else [(agent.CALL_END_TOPIC, "completed")])
        assert (directory / "capture.json").is_file()

    asyncio.run(check())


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
        "LIVEKIT_API_SECRET": "test-secret-with-at-least-thirty-two-characters",
        "GEMINI_API_KEY": ""}
    # 실제 uvicorn 소켓으로 띄우되, 토큰 발급 때 실제 LiveKit에 방을 만들지는 않는다.
    child = subprocess.Popen([sys.executable, "-c", "import sys, server, uvicorn\n"
        "async def create_room(*_args): pass\n"
        "server.create_room = create_room\n"
        "uvicorn.run(server.create_app, factory=True, host='127.0.0.1', port=int(sys.argv[1]),"
        " log_level='error', access_log=False)", str(port)],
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
            assert record["call"]["endReason"] == "trainee_hangup"
            assert record["evaluation"]["status"] == "not_configured"
            assert record["capture"]["traineeTranscript"] == "gemini-live-input"
            assert not list(directory.glob("*.wav"))
    finally:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
