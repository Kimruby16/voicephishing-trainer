"""Raw Gemini output and microphone artifacts; never infer RFs or speaker changes."""

import asyncio
import json
import math
import os
import time
import uuid
import wave
from pathlib import Path

from livekit import rtc

BACKEND = Path(__file__).resolve().parent


def record_root():
    return Path(os.getenv("TRAINING_DATA_DIR", str(BACKEND / "data" / "training"))).resolve()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4()}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


class TrainingCapture:
    def __init__(self, training_id, room, participant):
        if str(uuid.UUID(training_id)) != training_id:
            raise ValueError("Invalid training ID")
        self.directory = record_root() / training_id
        # Do not silently write artifacts for an unknown/misconfigured token server.
        self.session = json.loads((self.directory / "session.json").read_text(encoding="utf-8"))
        self.room = room
        self.participant = participant
        self.started_at = time.time()
        self.monotonic_start = time.monotonic()
        self.raw_callers = []
        self.tracks = []
        self.tasks = []
        self.streams = []
        self.track_ids = set()
        self.issues = []
        self.user_speech_detected = False
        self.caller_speech_detected = False
        self.finished = False
        room.on("track_subscribed", self.on_track)
        for publication in participant.track_publications.values():
            if publication.track:
                self.on_track(publication.track, publication, participant)

    def now(self):
        # Keep one wall-clock anchor so NTP adjustments do not reorder audio samples.
        return self.started_at + time.monotonic() - self.monotonic_start

    def on_track(self, track, publication, participant):
        if participant.identity != self.participant.identity or track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        if publication.source != rtc.TrackSource.SOURCE_MICROPHONE or track.sid in self.track_ids:
            return
        self.track_ids.add(track.sid)
        stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1)
        self.streams.append(stream)
        self.tasks.append(asyncio.create_task(self.record_audio(stream)))

    async def record_audio(self, stream):
        writer = None
        part = None
        last_arrival = None
        try:
            async for event in stream:
                frame = event.frame
                arrived = self.now()
                # Muting/unpublishing can remove frames rather than send silence. A new
                # WAV preserves that gap through its own measured offset.
                if writer is None or (last_arrival is not None and arrived - last_arrival > 0.25):
                    if writer:
                        writer.close()
                    file_name = f"mic-{len(self.tracks) + 1}.wav"
                    first_frame_at = arrived - frame.samples_per_channel / frame.sample_rate
                    part = {"file": file_name, "startMs": round((first_frame_at - self.started_at) * 1000), "samples": 0}
                    self.tracks.append(part)
                    writer = wave.open(str(self.directory / file_name), "wb")
                    writer.setnchannels(1)
                    writer.setsampwidth(2)
                    writer.setframerate(16000)
                writer.writeframesraw(bytes(frame.data))
                part["samples"] += frame.samples_per_channel
                last_arrival = arrived
        except asyncio.CancelledError:
            pass
        except Exception:
            self.issues.append("microphone_recording_failed")
        finally:
            if writer:
                writer.close()

    def attach_session(self, session):
        @session.on("conversation_item_added")
        def on_item(event):
            item = event.item
            if getattr(item, "role", None) != "assistant":
                return  # Gemini input transcription is deliberately NOT a trainee transcript.
            self.raw_callers.append({
                "id": item.id, "text": item.text_content, "metrics": dict(item.metrics),
                "interrupted": item.interrupted,
            })
            write_json(self.directory / "caller-events.json", self.raw_callers)

        @session.on("user_state_changed")
        def on_user(event):
            if event.new_state == "speaking":
                self.user_speech_detected = True

        @session.on("agent_state_changed")
        def on_agent(event):
            if event.new_state == "speaking":
                self.caller_speech_detected = True

        @session.on("error")
        def on_error(_event):
            self.issues.append("live_session_error")

    async def finish(self, session):
        if self.finished:
            return
        self.finished = True
        self.room.off("track_subscribed", self.on_track)
        try:
            await session.aclose()  # Drain/cancel the last reply before reading its final transcript.
        except Exception:
            self.issues.append("live_session_close_failed")
        for stream in self.streams:
            try:
                await stream.aclose()
            except Exception:
                self.issues.append("microphone_stream_close_failed")
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        turns = []
        for item in self.raw_callers:
            metrics = item["metrics"]
            start = metrics.get("started_speaking_at")
            end = metrics.get("stopped_speaking_at")
            if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in [start, end]):
                self.issues.append("caller_timing_missing")
                continue
            start_ms = round((start - self.started_at) * 1000)
            end_ms = round((end - self.started_at) * 1000)
            if start_ms < 0 or end_ms < start_ms:
                self.issues.append("caller_timing_invalid")
                continue
            text = item["text"]
            if not text or not text.strip():
                text = None
                self.issues.append("caller_transcript_missing")
            turns.append({"speaker": "C1", "startMs": start_ms, "endMs": end_ms, "text": text})
            if item["interrupted"]:
                # Gemini lacks word/audio alignment: interrupted text needs a review.
                self.issues.append("caller_interrupted_transcript_requires_review")
        if self.caller_speech_detected and not turns:
            self.issues.append("caller_transcript_missing")
        if not self.tracks:
            self.issues.append("microphone_audio_missing")
        if not self.caller_speech_detected:
            self.issues.append("caller_audio_missing")
        callers = [{**self.session["caller"], "joinedAtMs": 0}] if self.caller_speech_detected or turns else []
        write_json(self.directory / "agent.json", {
            "startedAtUnixMs": round(self.started_at * 1000), "endedAtUnixMs": round(self.now() * 1000),
            "callers": callers, "turns": turns, "tracks": self.tracks,
            "userSpeechDetected": self.user_speech_detected, "issues": list(dict.fromkeys(self.issues)),
        })
