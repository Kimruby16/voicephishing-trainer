"""Durable call storage. No Node process, transcription model, or scoring calls."""
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from models import FinishRequest, TrainingRecord
from settings import CALLER, SCENARIO, Settings


def unix_ms():
    return time.time_ns() // 1_000_000


def _sharing_retry(operation):
    # Windows readers can briefly prevent rename/delete. Keep the old JSON
    # intact and retry for at most 310 ms; permanent permission errors still fail.
    for attempt in range(6):
        try:
            return operation()
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.01 * 2 ** attempt)


def read_json(path):
    try:
        return json.loads(_sharing_retry(lambda: Path(path).read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None


def remove_json(path):
    _sharing_retry(lambda: Path(path).unlink(missing_ok=True))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4()}.tmp")
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.flush()
            os.fsync(output.fileno())
        _sharing_retry(lambda: os.replace(temp, path))
    finally:
        remove_json(temp)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def iso_time(value):
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class RecordStore:
    def __init__(self, settings: Settings):
        self.root = settings.data_dir.resolve()
        self.wait_seconds = settings.capture_wait_seconds
        self.tasks = {}
        self.locks = {}

    def directory(self, training_id):
        canonical = str(UUID(str(training_id)))
        if canonical != str(training_id).lower():
            raise ValueError("Invalid training ID")
        directory = self.root / canonical
        if directory.resolve().parent != self.root:
            raise ValueError("Invalid record path")
        return directory

    async def create(self, request):
        training_id, token = str(uuid4()), secrets.token_hex(32)
        session = {"trainingId": training_id, "userId": str(request.userId or uuid4()),
                   "client": request.client.model_dump() if request.client else None,
                   "scenario": SCENARIO, "caller": CALLER, "tokenHash": digest(token),
                   "createdAtUnixMs": unix_ms()}
        await asyncio.to_thread(write_json, self.directory(training_id) / "session.json", session)
        return training_id, token

    async def authorize(self, training_id, authorization):
        if not authorization or not authorization.startswith("Bearer "):
            return None
        token = authorization[7:]
        if len(token) != 64 or any(char not in "0123456789abcdef" for char in token):
            return None
        try:
            session = await asyncio.to_thread(read_json, self.directory(training_id) / "session.json")
        except ValueError:
            return None
        if session and hmac.compare_digest(digest(token), session.get("tokenHash", "")):
            return session
        return None

    async def finish(self, training_id, request: FinishRequest, session):
        lower = session["createdAtUnixMs"] - 60000
        if not lower <= request.endedAtUnixMs <= unix_ms() + 60000:
            raise ValueError("통화 종료 시각을 확인해 주세요.")
        if any(event.pressedAtUnixMs < lower for event in request.buttonPressEvents):
            raise ValueError("버튼 입력 시각을 확인해 주세요.")
        directory = self.directory(training_id)
        payload = request.model_dump(mode="json")
        async with self.locks.setdefault(training_id, asyncio.Lock()):
            existing = await asyncio.to_thread(read_json, directory / "finish.json")
            if existing is not None and existing != payload:
                raise ValueError("이미 다른 종료 기록이 저장되어 있습니다.")
            if existing is None:
                await asyncio.to_thread(write_json, directory / "finish.json", payload)
        self.schedule(training_id)

    def schedule(self, training_id):
        if training_id not in self.tasks:
            task = asyncio.create_task(self._finalize(training_id))
            self.tasks[training_id] = task
            task.add_done_callback(lambda _task: self.tasks.pop(training_id, None))

    async def _finalize(self, training_id):
        directory = self.directory(training_id)
        try:
            if await asyncio.to_thread(read_json, directory / "record.json"):
                return
            if await asyncio.to_thread(read_json, directory / "error.json"):
                return  # A stale poll may have queued this job; only /retry clears errors.
            deadline = asyncio.get_running_loop().time() + self.wait_seconds
            source = await asyncio.to_thread(read_json, directory / "capture.json")
            while source is None and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(min(0.25, max(0, deadline - asyncio.get_running_loop().time())))
                source = await asyncio.to_thread(read_json, directory / "capture.json")
            if source is None:
                await asyncio.to_thread(write_json, directory / "error.json", {
                    "code": "capture_missing", "error": "에이전트 기록을 받지 못했습니다. 에이전트와 공유 저장 경로를 확인해 주세요."})
                return
            session = await asyncio.to_thread(read_json, directory / "session.json")
            finished = await asyncio.to_thread(read_json, directory / "finish.json")
            result = build_record(session, source, finished)
            await asyncio.to_thread(write_json, directory / "record.json", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Do not return source data, file paths, or provider credentials in errors.
            await asyncio.to_thread(write_json, directory / "error.json", {
                "code": "record_processing_failed", "error": "통화 JSON을 저장하지 못했습니다. 원본 기록을 확인하고 다시 시도해 주세요."})

    async def status(self, training_id, retry=False):
        directory = self.directory(training_id)
        record = await asyncio.to_thread(read_json, directory / "record.json")
        if record:
            # Historical v3 files remain readable and are never rewritten by migration.
            return {"status": "saved" if record["capture"]["status"] == "complete" else "partial",
                    "fileName": f"{training_id}.json", "record": record}
        error = await asyncio.to_thread(read_json, directory / "error.json")
        if error and not retry:
            return {"status": "error", **error}
        if await asyncio.to_thread(read_json, directory / "finish.json"):
            if retry:
                await asyncio.to_thread(remove_json, directory / "error.json")
            self.schedule(training_id)
            return {"status": "processing"}
        return {"status": "recording"}

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def build_record(session, source, finished):
    if not source or not finished or type(source.get("startedAtUnixMs")) is not int:
        raise ValueError("Missing captured timestamps")
    origin = source["startedAtUnixMs"]
    duration = finished["endedAtUnixMs"] - origin
    if duration < 0:
        raise ValueError("Invalid call clock")
    issues = list(source.get("issues", []))
    if not session.get("client"):
        issues.append("client_metadata_missing")
    callers = source.get("callers", [])
    speakers = {caller["callerId"] for caller in callers} | {"trainee"}
    turns = []
    for original in source.get("turns", []):
        speaker = original.get("speaker")
        if speaker not in speakers:
            issues.append("unknown_speaker")
            continue
        text = original.get("text")
        if text is not None and not isinstance(text, str):
            raise ValueError("Invalid transcript")
        start, end = original.get("startMs"), original.get("endMs")
        for value in (start, end):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Invalid speech time")
        if start is not None and end is not None and end < start:
            raise ValueError("Invalid speech interval")
        if start is None or end is None:
            issues.append("speech_timing_missing")
        if end is not None and end > duration + finished["clockUncertaintyMs"] + 250:
            issues.append("turn_after_hangup")
        if text is None or not text.strip():
            issues.append("transcript_missing")
        turns.append({"speaker": speaker, "startMs": start, "endMs": end, "text": text})
    # Unknown timing stays visible after the timed turns; no invented timestamp.
    turns.sort(key=lambda turn: (turn["startMs"] is None, turn["startMs"] or 0))
    buttons = []
    for event in finished["buttonPressEvents"]:
        relative = event["pressedAtUnixMs"] - origin
        if 0 <= relative <= duration:
            buttons.append({"eventId": event["eventId"], "pressedAtMs": relative})
        else:
            issues.append("button_outside_call")
    result = {"schemaVersion": 4, "trainingId": session["trainingId"], "userId": session["userId"],
              "client": session.get("client"), "scenario": session["scenario"], "callers": callers,
              "call": {"startedAt": iso_time(origin), "endedAt": iso_time(finished["endedAtUnixMs"]),
                       "localDate": datetime.fromtimestamp(origin / 1000, timezone(timedelta(hours=9))).date().isoformat(),
                       "endReason": finished["endReason"]},
              "turns": [{"seq": index, **turn} for index, turn in enumerate(turns, 1)],
              "buttonPressEvents": buttons, "redFlagEvents": [],
              "capture": {"status": "partial" if issues else "complete", "issues": sorted(set(issues)),
                          "callerTranscript": "gemini-live-output", "traineeTranscript": "gemini-live-input",
                          "callerTiming": "agent-playout", "traineeTiming": "local-vad",
                          "buttonClockUncertaintyMs": finished["clockUncertaintyMs"], "devicePlaybackVerified": False}}
    return TrainingRecord.model_validate(result).model_dump(mode="json")
