import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from livekit.agents import llm
from livekit.agents.vad import VADEventType

from record_store import read_json, write_json
from settings import CALLER
from training_capture import TrainingCapture


class Session:
    def __init__(self):
        self.handlers = {}
        self.aclose = AsyncMock()

    def on(self, name):
        def register(callback):
            self.handlers[name] = callback
            return callback
        return register

    def emit(self, name, item):
        self.handlers[name](item)


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vpt-gemini-capture-")
        self.path = Path(self.temp.name).resolve()
        self.assertEqual(self.path.parent, Path(tempfile.gettempdir()).resolve())
        self.assertTrue(self.path.name.startswith("vpt-gemini-capture-"))
        self.addCleanup(self.temp.cleanup)
        write_json(self.path / "session.json", {"caller": CALLER})
        self.room = SimpleNamespace(on=Mock(), off=Mock())
        self.capture = TrainingCapture(self.path, self.room, SimpleNamespace(identity="trainee", track_publications={}), SimpleNamespace())
        self.capture.started_at_ms = 1000000
        self.capture.now_ms = Mock(return_value=5000)
        self.session = Session()
        self.capture.attach_session(self.session)

    async def asyncTearDown(self):
        await self.capture.finish(self.session)

    def output(self, text="발신자 원문", metrics=None):
        item = llm.ChatMessage(role="assistant", content=[text], metrics=metrics or {
            "started_speaking_at": 1001, "stopped_speaking_at": 1002})
        self.session.emit("conversation_item_added", SimpleNamespace(item=item))

    async def test_cumulative_input_and_final_item_do_not_duplicate_words(self):
        for text, final in [("네", False), ("네 확인하겠습니다.", False), ("네 확인하겠습니다.", True)]:
            self.capture.accept_input("U1", text, final)
        self.session.emit("conversation_item_added", SimpleNamespace(item=llm.ChatMessage(
            id="U1", role="user", content=["네 확인하겠습니다."])))
        self.capture.speech = [{"startMs": 2000, "endMs": 3000}]
        self.output()
        result = self.capture.captured_record()
        trainee = [turn for turn in result["turns"] if turn["speaker"] == "trainee"]
        self.assertEqual(trainee, [{"speaker": "trainee", "text": "네 확인하겠습니다.", "startMs": 2000, "endMs": 3000}])
        self.assertEqual(len(self.capture.inputs), 1)
        self.assertEqual(result["issues"], [])

    async def test_transcript_receipt_time_is_not_used_as_a_speech_time(self):
        self.capture.accept_input("U1", "  실제 입력 원문  ", True)
        result = self.capture.captured_record()
        self.assertEqual(result["turns"][0]["text"], "  실제 입력 원문  ")
        self.assertIsNone(result["turns"][0]["startMs"])
        self.assertIsNone(result["turns"][0]["endMs"])
        self.assertIn("trainee_timing_missing", result["issues"])

    async def test_ambiguous_multiple_intervals_remain_explicit(self):
        self.capture.accept_input("U1", "입력 전사", True)
        self.capture.speech = [{"startMs": 1000, "endMs": 2000}, {"startMs": 3000, "endMs": 4000}]
        result = self.capture.captured_record()
        self.assertIn("trainee_alignment_ambiguous", result["issues"])
        self.assertEqual((result["turns"][0]["startMs"], result["turns"][0]["endMs"]), (1000, 4000))

    async def test_missing_input_transcript_retains_observed_speech(self):
        self.capture.speech = [{"startMs": 1000, "endMs": 2000}]
        result = self.capture.captured_record()
        self.assertIn("trainee_transcript_missing", result["issues"])
        self.assertIsNone(result["turns"][0]["text"])
        self.assertEqual(result["turns"][0]["startMs"], 1000)

    async def test_interim_text_on_hangup_is_not_dropped_or_marked_final(self):
        self.capture.accept_input("U1", "종료 직전의 미완성 전사", False)
        await self.capture.finish(self.session)
        source = read_json(self.path / "capture.json")
        self.assertEqual(source["turns"][0]["text"], "종료 직전의 미완성 전사")
        self.assertIn("trainee_transcript_incomplete", source["issues"])
        self.assertFalse(read_json(self.path / "transcript-events.json")["inputTranscripts"][0]["final"])

    async def test_shutdown_drains_final_input_and_does_not_write_wav(self):
        async def final_input():
            self.capture.accept_input("U1", "마지막 전사", True)
        self.session.aclose.side_effect = final_input
        await self.capture.finish(self.session)
        await self.capture.finish(self.session)
        self.assertEqual(read_json(self.path / "capture.json")["turns"][0]["text"], "마지막 전사")
        self.session.aclose.assert_awaited_once()
        self.assertEqual(list(self.path.glob("*.wav")), [])

    async def test_vad_boundaries_use_audio_offsets_and_remove_detection_silence(self):
        async def events():
            yield SimpleNamespace(type=VADEventType.START_OF_SPEECH, timestamp=1.0, speech_duration=0.1)
            yield SimpleNamespace(type=VADEventType.END_OF_SPEECH, timestamp=2.0, silence_duration=0.5)
        await self.capture._monitor_vad(events(), 200)
        self.assertEqual(self.capture.speech, [{"startMs": 1100, "endMs": 1700}])

    async def test_open_speech_on_disconnect_has_no_invented_end(self):
        async def events():
            yield SimpleNamespace(type=VADEventType.START_OF_SPEECH, timestamp=1.0, speech_duration=0.1)
        await self.capture._monitor_vad(events(), 200)
        self.assertIsNone(self.capture.speech[0]["endMs"])
        self.assertIn("trainee_speech_cut_off", self.capture.issues)

    async def test_invalid_caller_metrics_keep_text_and_raw_snapshot_json_safe(self):
        self.output(metrics={"started_speaking_at": float("nan")})
        await self.capture.finish(self.session)
        source = read_json(self.path / "capture.json")
        self.assertEqual(source["turns"][0]["text"], "발신자 원문")
        self.assertIsNone(source["turns"][0]["startMs"])
        self.assertIn("caller_timing_missing", source["issues"])

    async def test_late_interim_does_not_replace_a_final_transcript(self):
        self.capture.accept_input("U1", "확인하고 끊겠습니다.", True)
        self.capture.accept_input("U1", "확인하고", False)
        self.assertEqual(self.capture.inputs["U1"]["text"], "확인하고 끊겠습니다.")
        self.assertTrue(self.capture.inputs["U1"]["final"])

    async def test_vad_close_failure_still_writes_captured_transcripts(self):
        self.output()
        monitor = asyncio.create_task(asyncio.sleep(0))
        detector = SimpleNamespace(aclose=AsyncMock(side_effect=RuntimeError("test close failure")))
        self.capture.monitors.append((detector, monitor))
        await self.capture.finish(self.session)
        source = read_json(self.path / "capture.json")
        self.assertEqual(source["turns"][0]["text"], "발신자 원문")
        self.assertIn("speech_timing_close_failed", source["issues"])

    async def test_raw_journal_failure_does_not_prevent_final_capture(self):
        self.output()
        original = write_json

        def fail_journal(path, value):
            if Path(path).name == "transcript-events.json":
                raise OSError("test locked journal")
            original(path, value)

        with patch("training_capture.write_json", side_effect=fail_journal):
            await self.capture.finish(self.session)
        source = read_json(self.path / "capture.json")
        self.assertEqual(source["turns"][0]["text"], "발신자 원문")
        self.assertIn("raw_transcript_save_failed", source["issues"])

    async def test_live_connection_error_keeps_existing_transcripts_and_marks_journal_dirty(self):
        self.output("끊기기 전에 받은 전사")
        self.capture.dirty = False
        self.session.emit("error", SimpleNamespace())
        self.assertTrue(self.capture.dirty)
        await self.capture.finish(self.session)
        source = read_json(self.path / "capture.json")
        self.assertEqual(source["turns"][0]["text"], "끊기기 전에 받은 전사")
        self.assertIn("live_session_error", source["issues"])
