"""Post-call local Whisper worker. Called by Node outside the agent shutdown deadline."""

import argparse
import json
import os
import wave
from pathlib import Path
from dotenv import load_dotenv

from training_capture import BACKEND, write_json

load_dotenv(BACKEND / '.env')
os.environ.setdefault('HF_HOME', str(BACKEND / 'data' / 'huggingface'))


def load_microphone_wave(path):
    """The capture contract is 16 kHz mono PCM16, already at Whisper's input rate.

    Read that format directly; PyAV 19 removed an argument used by faster-whisper
    1.2.1's generic file decoder. Passing a waveform also avoids implicit resampling.
    """
    import numpy as np
    with wave.open(str(path), "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getcomptype()) != (16000, 1, 2, "NONE"):
            raise ValueError("Expected 16 kHz mono PCM16 microphone audio")
        return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(np.float32) / 32768.0


def transcribe(directory):
    source = json.loads((directory / "agent.json").read_text(encoding="utf-8"))
    issues = source["issues"]
    trainee_turns = []
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(os.getenv("WHISPER_MODEL", "base"), device="cpu", compute_type="int8",
                             download_root=str(BACKEND / "data" / "whisper-models"), local_files_only=True)
        for track in source["tracks"]:
            if track["samples"] == 0:
                continue
            path = (directory / track["file"]).resolve()
            if path.parent != directory.resolve():
                raise ValueError("Invalid microphone path")
            previous_count = len(trainee_turns)
            segments, info = model.transcribe(load_microphone_wave(path), language="ko", vad_filter=True,
                                           condition_on_previous_text=False, beam_size=5)
            for segment in segments:
                if not segment.text.strip():
                    continue
                trainee_turns.append({"speaker": "trainee",
                    "startMs": track["startMs"] + round(segment.start * 1000),
                    "endMs": track["startMs"] + round(segment.end * 1000), "text": segment.text})
            if info.duration_after_vad > 0.2 and len(trainee_turns) == previous_count:
                issues.append("trainee_speech_without_transcript")
        if source.get("userSpeechDetected") and not trainee_turns:
            issues.append("trainee_speech_without_transcript")
    except Exception:
        # Preserve Gemini and raw audio even if Whisper is missing/unavailable.
        issues.append("whisper_transcription_failed")
    source["turns"].extend(trainee_turns)
    source["issues"] = list(dict.fromkeys(issues))
    write_json(directory / "transcript.json", source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", nargs="?")
    parser.add_argument("--download-model", action="store_true")
    args = parser.parse_args()
    if args.download_model:
        from faster_whisper import WhisperModel
        WhisperModel(os.getenv("WHISPER_MODEL", "base"), device="cpu", compute_type="int8",
                     download_root=str(BACKEND / "data" / "whisper-models"))
        print("Whisper model ready")
    elif args.directory:
        transcribe(Path(args.directory).resolve())
    else:
        parser.error("directory or --download-model is required")
