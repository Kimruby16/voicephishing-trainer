import asyncio
import json
import tempfile
import unittest
import uuid
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from livekit import rtc
from livekit.agents import llm
from training_capture import TrainingCapture, write_json


class Session:
    def __init__(self):
        self.handlers = {}
        self.aclose = AsyncMock()

    def on(self, event):
        def register(callback):
            self.handlers[event] = callback
            return callback
        return register

    def emit(self, event, value):
        self.handlers[event](value)


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vpt-capture-tests-")
        root = Path(self.temp.name).resolve()
        self.assertEqual(root.parent, Path(tempfile.gettempdir()).resolve())
        self.assertTrue(root.name.startswith("vpt-capture-tests-"))
        self.addCleanup(self.temp.cleanup)
        self.directory = root / str(uuid.uuid4())
        write_json(self.directory / "session.json", {"caller": {
            "callerId": "C1", "persona": "테스트 역할", "displayName": "검증용 발신자", "displayNumber": "000-0000-0000"}})
        self.room = SimpleNamespace(on=Mock(), off=Mock())
        self.participant = SimpleNamespace(identity="trainee-test", track_publications={})
        with patch("training_capture.record_root", return_value=root):
            self.capture = TrainingCapture(self.directory.name, self.room, self.participant)
        self.capture.started_at = 1000
        self.session = Session()
        self.capture.attach_session(self.session)

    def item(self, text, metrics=None, role="assistant", interrupted=False):
        self.session.emit("conversation_item_added", SimpleNamespace(item=llm.ChatMessage(
            role=role, content=[text] if text is not None else [], metrics=metrics or {}, interrupted=interrupted)))

    def saved(self):
        return json.loads((self.directory / "agent.json").read_text(encoding="utf-8"))

    async def test_only_real_assistant_output_is_used_and_original_text_is_preserved(self):
        self.item(" Gemini 입력 전사는 사용하지 않음 ", role="user")
        self.item("  실제 출력 전사 원문  ", {"started_speaking_at": 1001, "stopped_speaking_at": 1002})
        self.session.emit("agent_state_changed", SimpleNamespace(new_state="speaking"))
        await self.capture.finish(self.session)
        source = self.saved()
        self.assertEqual(source["turns"], [{"speaker": "C1", "startMs": 1000, "endMs": 2000, "text": "  실제 출력 전사 원문  "}])
        self.assertEqual(source["callers"][0]["joinedAtMs"], 0)
        self.assertEqual(len(json.loads((self.directory / "caller-events.json").read_text(encoding="utf-8"))), 1)
        self.assertNotIn("confidence", source["turns"][0])

    async def test_missing_timing_is_not_invented(self):
        self.item("시각 없는 전사")
        await self.capture.finish(self.session)
        self.assertEqual(self.saved()["turns"], [])
        self.assertIn("caller_timing_missing", self.saved()["issues"])

    async def test_missing_text_and_interruption_are_explicit(self):
        self.item(None, {"started_speaking_at": 1001, "stopped_speaking_at": 1002}, interrupted=True)
        await self.capture.finish(self.session)
        self.assertIsNone(self.saved()["turns"][0]["text"])
        self.assertIn("caller_transcript_missing", self.saved()["issues"])
        self.assertIn("caller_interrupted_transcript_requires_review", self.saved()["issues"])

    async def test_shutdown_drains_the_final_transcript_and_is_idempotent(self):
        async def final_reply():
            self.item("마지막 발언", {"started_speaking_at": 1003, "stopped_speaking_at": 1004})
        self.session.aclose.side_effect = final_reply
        await self.capture.finish(self.session)
        await self.capture.finish(self.session)
        self.assertEqual(self.saved()["turns"][0]["text"], "마지막 발언")
        self.session.aclose.assert_awaited_once()

    async def test_received_audio_samples_and_mute_gaps_preserve_separate_offsets(self):
        frame = rtc.AudioFrame.create(sample_rate=16000, num_channels=1, samples_per_channel=160)
        async def frames():
            for _ in range(3):
                yield SimpleNamespace(frame=frame)
        self.capture.now = Mock(side_effect=[1000.01, 1000.02, 1001.01])
        await self.capture.record_audio(frames())
        self.assertEqual([track["startMs"] for track in self.capture.tracks], [0, 1000])
        self.assertEqual([track["samples"] for track in self.capture.tracks], [320, 160])
        with wave.open(str(self.directory / "mic-1.wav"), "rb") as wav:
            self.assertEqual(wav.getnframes(), 320)
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.getnchannels(), 1)

    async def test_audio_stream_failure_is_reported(self):
        async def broken():
            raise RuntimeError("test stream failure")
            yield
        await self.capture.record_audio(broken())
        await self.capture.finish(self.session)
        self.assertIn("microphone_recording_failed", self.saved()["issues"])

    async def test_stream_close_failure_still_saves_available_transcript(self):
        self.item("보존할 발언", {"started_speaking_at": 1001, "stopped_speaking_at": 1002})
        self.capture.streams = [SimpleNamespace(aclose=AsyncMock(side_effect=RuntimeError("close failed")))]
        await self.capture.finish(self.session)
        self.assertEqual(self.saved()["turns"][0]["text"], "보존할 발언")
        self.assertIn("microphone_stream_close_failed", self.saved()["issues"])


if __name__ == "__main__":
    unittest.main()
