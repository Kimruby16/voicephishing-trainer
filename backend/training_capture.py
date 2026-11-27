"""Capture both Gemini transcripts and independently observed speech intervals.

VAD measures timing only; it never transcribes audio. No Whisper or raw WAV files
are produced. Uncertain alignment retains the transcript with nullable timing.
"""
import asyncio
import copy
import math
import time

from livekit import rtc
from livekit.agents.vad import VADEventType

from record_store import read_json, write_json


def finite(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


class TrainingCapture:
    def __init__(self, directory, room, participant, vad):
        self.directory, self.room, self.participant, self.vad = directory, room, participant, vad
        self.config = read_json(directory / "session.json")
        if self.config is None:
            raise ValueError("Unknown training session or mismatched data directory")
        self.started_at_ms = time.time_ns() // 1_000_000
        self.monotonic_start = time.monotonic()
        self.inputs, self.outputs, self.speech = {}, {}, []
        self.issues = set()
        self.audio_streams, self.readers, self.monitors = [], [], []
        self.track_ids = set()
        self.caller_spoke = False
        self.caller_playout = None
        self.interrupted_playout_text = None
        self.finishing, self.closed, self.dirty = False, False, False
        self.flush_stop = asyncio.Event()
        self.flush_task = asyncio.create_task(self._flush_loop())
        self.room.on("track_subscribed", self.on_track)
        for publication in participant.track_publications.values():
            if publication.track:
                self.on_track(publication.track, publication, participant)

    def now_ms(self):
        return round((time.monotonic() - self.monotonic_start) * 1000)

    def raw_snapshot(self):
        return copy.deepcopy({"startedAtUnixMs": self.started_at_ms, "inputTranscripts": list(self.inputs.values()),
                              "assistantItems": list(self.outputs.values()), "speechIntervals": self.speech,
                              "issues": sorted(self.issues)})

    async def _flush_loop(self):
        while not self.flush_stop.is_set():
            try:
                await asyncio.wait_for(self.flush_stop.wait(), timeout=0.5)
                break
            except TimeoutError:
                pass
            if self.dirty:
                self.dirty = False
                try:
                    await asyncio.to_thread(write_json, self.directory / "transcript-events.json", self.raw_snapshot())
                except Exception:
                    self.issues.add("raw_transcript_save_failed")

    def attach_session(self, session):
        @session.on("user_input_transcribed")
        def on_input(event):
            self.accept_input(event.item_id, event.transcript, event.is_final)

        @session.on("conversation_item_added")
        def on_item(event):
            item = event.item
            if self.closed:
                return
            if getattr(item, "role", None) == "user":
                self.accept_input(item.id, item.text_content, True)
                entry = self.inputs.get(item.id)
                if entry is not None:
                    for field in ("started_speaking_at", "stopped_speaking_at"):
                        value = finite(item.metrics.get(field))
                        if value is not None:
                            entry[field] = value
                            self.dirty = True
            elif getattr(item, "role", None) == "assistant":
                text = item.text_content
                played_prefix = bool(item.interrupted and text and text == self.interrupted_playout_text)
                self.outputs[item.id] = {"id": item.id, "text": item.text_content,
                    "start": finite(item.metrics.get("started_speaking_at")),
                    "end": finite(item.metrics.get("stopped_speaking_at")), "interrupted": item.interrupted,
                    "playedPrefixVerified": played_prefix}
                self.interrupted_playout_text = None
                self.dirty = True

        @session.on("agent_state_changed")
        def on_agent(event):
            if event.new_state == "speaking":
                self.caller_spoke = True

        @session.on("error")
        def on_error(_event):
            self.issues.add("live_session_error")
            self.dirty = True

    def attach_caller_playout(self, audio):
        if audio is not None:
            self.caller_playout = audio
            audio.on("playback_finished", self.on_caller_playout)

    def on_caller_playout(self, event):
        # Compare the SDK chat item to the actual synchronized playout prefix.
        # An interrupted chat item can otherwise contain text that never played.
        self.interrupted_playout_text = (
            event.synchronized_transcript if event.interrupted and event.playback_position > 0 else None)

    def accept_input(self, item_id, transcript, final):
        if self.closed or not transcript:
            return
        if not item_id:
            self.issues.add("trainee_item_id_missing")
            item_id = f"unidentified-input-{len(self.inputs) + 1}"
        existing = self.inputs.get(item_id)
        if existing and existing["final"] and (not final or existing["text"] == transcript):
            return
        now = self.now_ms()
        # SDK events contain cumulative text; replace by item ID instead of
        # concatenating chunks and duplicating the person's words.
        self.inputs[item_id] = {**(existing or {}), "id": item_id, "text": transcript, "final": bool(final),
                               "firstSeenMs": existing["firstSeenMs"] if existing else now, "lastSeenMs": now}
        self.dirty = True

    def on_track(self, track, publication, participant):
        if self.finishing or participant.identity != self.participant.identity:
            return
        if track.kind != rtc.TrackKind.KIND_AUDIO or publication.source != rtc.TrackSource.SOURCE_MICROPHONE or track.sid in self.track_ids:
            return
        self.track_ids.add(track.sid)
        stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1)
        self.audio_streams.append(stream)
        self.readers.append(asyncio.create_task(self._read_audio(stream)))

    async def _monitor_vad(self, stream, offset_ms):
        opened = None
        try:
            async for event in stream:
                if event.type == VADEventType.START_OF_SPEECH:
                    opened = {"startMs": offset_ms + round((event.timestamp - event.speech_duration) * 1000), "endMs": None}
                    self.speech.append(opened)
                    self.dirty = True
                elif event.type == VADEventType.END_OF_SPEECH and opened is not None:
                    opened["endMs"] = offset_ms + round((event.timestamp - event.silence_duration) * 1000)
                    opened = None
                    self.dirty = True
        except Exception:
            self.issues.add("speech_timing_failed")
        finally:
            if opened is not None:
                # Audio ended before a measured end-of-speech. Do not substitute
                # transcript receipt time or call hangup for the missing boundary.
                self.issues.add("trainee_speech_cut_off")

    async def _end_vad(self, stream):
        try:
            stream.end_input()
        except RuntimeError:
            pass

    async def _read_audio(self, audio):
        detector, last_arrival = None, None
        try:
            async for event in audio:
                frame = event.frame
                arrived = self.now_ms()
                if detector is None or (last_arrival is not None and arrived - last_arrival > 250):
                    if detector is not None:
                        await self._end_vad(detector)
                    detector = self.vad.stream()
                    offset = arrived - round(frame.samples_per_channel / frame.sample_rate * 1000)
                    monitor = asyncio.create_task(self._monitor_vad(detector, offset))
                    self.monitors.append((detector, monitor))
                detector.push_frame(frame)
                last_arrival = arrived
        except asyncio.CancelledError:
            raise
        except Exception:
            self.issues.add("microphone_timing_stream_failed")
        finally:
            if detector is not None:
                await self._end_vad(detector)

    def _input_turns(self):
        items = list(self.inputs.values())
        spans = sorted(self.speech, key=lambda span: span["startMs"])
        assignments = [None] * len(items)
        valid = lambda span: (type(span["startMs"]) is int and span["startMs"] >= 0 and
                              (span["endMs"] is None or span["endMs"] >= span["startMs"]))
        reserved = set()
        for index, item in enumerate(items):
            start = self._relative_ms(item.get("started_speaking_at"))
            end = self._relative_ms(item.get("stopped_speaking_at"))
            if start is None or end is None or end < start:
                continue
            assignments[index] = {"startMs": start, "endMs": end}
            reserved.update(n for n, span in enumerate(spans) if valid(span)
                            and span["startMs"] <= end and (span["endMs"] is None or span["endMs"] >= start))

        pending = [(index, item) for index, item in enumerate(items) if assignments[index] is None]
        if any(previous["lastSeenMs"] >= current["firstSeenMs"]
               for (_, previous), (_, current) in zip(pending, pending[1:])):
            self.issues.add("trainee_alignment_ambiguous")
        elif pending and all(valid(span) for span in spans):
            # Receipt times delimit candidate groups, never the speech itself.
            # Leave spans starting after the final receipt in the raw journal.
            cursor = 0
            for index, item in pending:
                cutoff = item["lastSeenMs"]
                first = cursor
                while cursor < len(spans) and spans[cursor]["startMs"] <= cutoff:
                    cursor += 1
                group = [spans[n] for n in range(first, cursor) if n not in reserved]
                if len(group) == 1 and group[0]["startMs"] <= item["firstSeenMs"]:
                    # A start-only Gemini metric can be stamped during response
                    # processing. It cannot establish a speech boundary by itself.
                    marker = self._relative_ms(item.get("started_speaking_at"))
                    conflicts = marker is not None and any(
                        span is not group[0] and span["endMs"] is not None
                        and span["startMs"] <= marker <= span["endMs"] for span in spans)
                    if conflicts:
                        self.issues.add("trainee_alignment_ambiguous")
                    else:
                        assignments[index] = group[0]
                elif group:
                    self.issues.add("trainee_alignment_ambiguous")
                else:
                    self.issues.add("trainee_timing_missing")
        elif pending:
            self.issues.add("trainee_timing_missing")
        turns = []
        for item, interval in zip(items, assignments):
            if not item["final"]:
                self.issues.add("trainee_transcript_incomplete")
            turns.append({"speaker": "trainee", "text": item["text"],
                          "startMs": interval["startMs"] if interval else None,
                          "endMs": interval["endMs"] if interval else None})
        if spans and not items:
            self.issues.add("trainee_transcript_missing")
            turns.extend({"speaker": "trainee", "text": None,
                          "startMs": span["startMs"] if valid(span) else None,
                          "endMs": span["endMs"] if valid(span) else None} for span in spans)
        return turns

    def _relative_ms(self, value):
        if finite(value) is None:
            return None
        relative = round(value * 1000 - self.started_at_ms)
        return relative if relative >= 0 else None

    def captured_record(self):
        turns = self._input_turns()
        for item in self.outputs.values():
            timing = [self._relative_ms(item[field]) for field in ("start", "end")]
            if timing[0] is not None and timing[1] is not None and timing[1] < timing[0]:
                timing = [None, None]
            if None in timing:
                self.issues.add("caller_timing_missing")
            if item["interrupted"]:
                self.issues.add("caller_interrupted_transcript_synced" if item.get("playedPrefixVerified")
                                else "caller_interrupted_transcript_requires_review")
            turn = {"speaker": "C1", "text": item["text"], "startMs": timing[0], "endMs": timing[1]}
            if item.get("playedPrefixVerified"):
                turn["playedPrefixVerified"] = True
            turns.append(turn)
        if self.caller_spoke and not self.outputs:
            self.issues.add("caller_transcript_missing")
        if not self.caller_spoke and not self.outputs:
            self.issues.add("caller_audio_missing")
        return {"startedAtUnixMs": self.started_at_ms,
                "callers": [{**self.config["caller"], "joinedAtMs": 0}] if self.caller_spoke or self.outputs else [],
                "turns": turns, "issues": sorted(self.issues)}

    async def finish(self, session):
        if self.finishing:
            return
        self.finishing = True
        self.room.off("track_subscribed", self.on_track)
        try:
            await asyncio.wait_for(session.aclose(), timeout=6)
        except Exception:
            self.issues.add("session_close_failed")
        for stream in self.audio_streams:
            try:
                await asyncio.wait_for(stream.aclose(), timeout=1)
            except Exception:
                self.issues.add("microphone_stream_close_failed")
        for task in self.readers:
            task.cancel()
        await asyncio.gather(*self.readers, return_exceptions=True)
        for detector, monitor in self.monitors:
            try:
                await asyncio.wait_for(asyncio.shield(monitor), timeout=2)
            except Exception:
                self.issues.add("speech_timing_drain_failed")
            finally:
                try:
                    await detector.aclose()
                except Exception:
                    self.issues.add("speech_timing_close_failed")
                if not monitor.done():
                    monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
        self.closed = True
        if self.caller_playout is not None:
            self.caller_playout.off("playback_finished", self.on_caller_playout)
        self.flush_stop.set()
        await asyncio.gather(self.flush_task, return_exceptions=True)
        try:
            await asyncio.to_thread(write_json, self.directory / "transcript-events.json", self.raw_snapshot())
        except (OSError, ValueError, TypeError):
            self.issues.add("raw_transcript_save_failed")
        result = self.captured_record()
        await asyncio.to_thread(write_json, self.directory / "capture.json", result)
