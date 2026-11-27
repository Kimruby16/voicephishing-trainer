from uuid import uuid4
import asyncio
import threading
import time

import pytest

from record_store import RecordStore, build_record, read_json, write_json
from settings import CALLER, SCENARIO, Settings

ORIGIN = 1794672000000
SESSION = {"trainingId": str(uuid4()), "userId": str(uuid4()), "client": {
    "appVersion": "test", "buildType": "dev", "platform": "web"}, "scenario": SCENARIO}


def source(turns):
    return {"startedAtUnixMs": ORIGIN, "callers": [{**CALLER, "joinedAtMs": 0}], "issues": [], "turns": turns}


def finished(reason="trainee_hangup"):
    return {"endedAtUnixMs": ORIGIN + 10000, "endReason": reason, "clockUncertaintyMs": 0, "buttonPressEvents": []}


@pytest.mark.parametrize("reason", ["completed", "trainee_hangup", "interrupted", "error"])
def test_end_reasons_silence_and_empty_rf(reason):
    record = build_record(SESSION, source([{ "speaker": "C1", "startMs": 0, "endMs": 500, "text": "발신자"}]), finished(reason))
    assert record["call"]["endReason"] == reason
    assert record["collectedPda"] is None
    assert record["buttonPressEvents"] == record["redFlagEvents"] == []
    assert not any(turn["speaker"] == "trainee" for turn in record["turns"])
    assert record["capture"]["traineeTranscript"] == "gemini-live-input"
    assert all("confidence" not in turn for turn in record["turns"])


def test_preserves_text_when_timing_missing_and_does_not_replace_with_receipt_time():
    original = [{"speaker": "trainee", "startMs": None, "endMs": None, "text": "시각 없는 실제 전사"},
                {"speaker": "C1", "startMs": 1000, "endMs": 2000, "text": None}]
    record = build_record(SESSION, source(original), finished())
    assert record["capture"]["status"] == "partial"
    assert record["turns"][1]["text"] == "시각 없는 실제 전사"
    assert record["turns"][1]["startMs"] is None
    assert record["turns"][1]["endMs"] is None
    assert set(record["capture"]["issues"]) == {"speech_timing_missing", "transcript_missing"}
    assert original[0]["startMs"] is None


def test_preserves_multiple_explicit_callers():
    captured = source([{ "speaker": "C2", "startMs": 5000, "endMs": 6000, "text": "두 번째 발신자"},
                       {"speaker": "C1", "startMs": 100, "endMs": 1000, "text": "첫 발신자"}])
    captured["callers"].append({**CALLER, "callerId": "C2", "joinedAtMs": 5000})
    record = build_record(SESSION, captured, finished())
    assert [turn["speaker"] for turn in record["turns"]] == ["C1", "C2"]
    assert record["callers"][1]["joinedAtMs"] == 5000


@pytest.mark.parametrize("offset,issue", [(100, False), (1000, True)])
def test_ai_hangup_reconciles_only_plausible_clock_skew(offset, issue):
    capture = source([{"speaker": "C1", "startMs": 9000, "endMs": 10000 + offset, "text": "안녕히 계세요."}])
    record = build_record(SESSION, capture, finished("completed"))
    assert ("turn_after_hangup" in record["capture"]["issues"]) is issue
    assert record["call"]["endedAt"] == ("2026-11-14T16:00:10.000Z" if issue else "2026-11-14T16:00:10.100Z")


@pytest.mark.parametrize("verified,end,expected,issue", [
    (True, 10274, 10000, False), (False, 10274, 10274, True), (True, 10501, 10501, True),
])
def test_manual_hangup_caps_only_verified_playout_within_agent_stop_poll(verified, end, expected, issue):
    capture = source([{"speaker": "C1", "startMs": 9000, "endMs": end, "text": "다음 안내입니다.",
                       "playedPrefixVerified": verified}])
    record = build_record(SESSION, capture, finished())
    assert record["turns"][0]["endMs"] == expected
    assert record["call"]["endedAt"] == "2026-11-14T16:00:10.000Z"
    assert ("turn_after_hangup" in record["capture"]["issues"]) is issue


def test_no_record_without_observed_origin_and_no_invented_negative_interval():
    with pytest.raises(ValueError):
        build_record(SESSION, {"turns": []}, finished())
    with pytest.raises(ValueError):
        build_record(SESSION, source([{ "speaker": "trainee", "startMs": -1, "endMs": 100, "text": "원문"}]), finished())


def test_atomic_save_survives_a_concurrent_short_lived_reader(tmp_path):
    path = tmp_path / "record.json"
    write_json(path, {"revision": 1})
    opened = threading.Event()

    def reader():
        with path.open(encoding="utf-8") as source_file:
            opened.set()
            time.sleep(0.05)
            assert '"revision": 1' in source_file.read()

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        assert opened.wait(timeout=2)
        write_json(path, {"revision": 2})
    finally:
        thread.join(timeout=2)
    assert read_json(path) == {"revision": 2}


def test_a_stale_queued_job_does_not_overwrite_a_terminal_error(tmp_path):
    async def check():
        store = RecordStore(Settings(data_dir=tmp_path))
        training_id = str(uuid4())
        directory = store.directory(training_id)
        error = {"code": "capture_missing", "error": "보존할 기존 오류"}
        write_json(directory / "error.json", error)
        store.schedule(training_id)
        await store.tasks[training_id]
        assert read_json(directory / "error.json") == error
        await store.close()
    asyncio.run(check())
