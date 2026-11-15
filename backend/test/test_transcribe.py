import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from training_capture import write_json
from transcribe import transcribe


class TranscribeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="vpt-whisper-tests-")
        self.directory = Path(self.temp.name).resolve()
        self.assertEqual(self.directory.parent, Path(tempfile.gettempdir()).resolve())
        self.assertTrue(self.directory.name.startswith("vpt-whisper-tests-"))
        self.addCleanup(self.temp.cleanup)
        self.source = {"startedAtUnixMs": 1000000, "callers": [], "issues": [], "userSpeechDetected": False,
            "turns": [{"speaker": "C1", "startMs": 0, "endMs": 1000, "text": "발신자 원문"}],
            "tracks": [{"file": "mic-1.wav", "startMs": 3200, "samples": 16000}]}
        write_json(self.directory / "agent.json", self.source)
        with wave.open(str(self.directory / "mic-1.wav"), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\x00\x40" + b"\x00\x00" * 15999)
        self.model = Mock()
        self.constructor = Mock(return_value=self.model)
        self.module = SimpleNamespace(WhisperModel=self.constructor)

    def run_worker(self):
        with patch.dict(sys.modules, {"faster_whisper": self.module}):
            transcribe(self.directory)
        return json.loads((self.directory / "transcript.json").read_text(encoding="utf-8"))

    def test_whisper_offsets_original_text_and_no_fabricated_confidence(self):
        self.model.transcribe.return_value = (iter([SimpleNamespace(start=0.5, end=1.2, text="  수신자 원문  ", avg_logprob=-0.1)]), SimpleNamespace(duration_after_vad=1))
        result = self.run_worker()
        self.assertEqual(result["turns"][1], {"speaker": "trainee", "startMs": 3700, "endMs": 4400, "text": "  수신자 원문  "})
        self.assertEqual(result["turns"][0], self.source["turns"][0])
        self.assertEqual(result["issues"], [])
        self.assertTrue(self.constructor.call_args.kwargs["local_files_only"])
        waveform = self.model.transcribe.call_args.args[0]
        self.assertEqual(str(waveform.dtype), "float32")
        self.assertEqual(waveform.shape, (16000,))
        self.assertEqual(float(waveform[0]), 0.5)
        self.assertEqual(json.loads((self.directory / "agent.json").read_text(encoding="utf-8")), self.source)

    def test_silent_trainee_is_allowed_without_placeholder_speech(self):
        self.model.transcribe.return_value = (iter([]), SimpleNamespace(duration_after_vad=0))
        result = self.run_worker()
        self.assertEqual(result["turns"], self.source["turns"])
        self.assertEqual(result["issues"], [])

    def test_detected_speech_with_no_transcript_is_not_reported_as_silence(self):
        self.model.transcribe.return_value = (iter([]), SimpleNamespace(duration_after_vad=1))
        result = self.run_worker()
        self.assertIn("trainee_speech_without_transcript", result["issues"])

    def test_whisper_failure_preserves_caller_and_records_failure(self):
        self.constructor.side_effect = RuntimeError("test model failure")
        result = self.run_worker()
        self.assertEqual(result["turns"], self.source["turns"])
        self.assertIn("whisper_transcription_failed", result["issues"])

    def test_unexpected_sample_rate_is_reported_instead_of_using_wrong_timestamps(self):
        with wave.open(str(self.directory / "mic-1.wav"), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b"\x00\x00" * 8000)
        result = self.run_worker()
        self.assertIn("whisper_transcription_failed", result["issues"])
        self.model.transcribe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
