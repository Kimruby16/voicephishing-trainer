"""Persistent second-stage jobs; all analyzers are synthetic, never live."""
import asyncio
import copy
import json

import pytest

from behavior_samples import behavior_record, successful_proposal
from models import ResponseBehaviorEvaluation
from record_store import RecordStore, read_json, write_json
from settings import Settings
from response_behavior import validate_and_score_behavior
from test_evaluation import Analyzer


class BehaviorAnalyzer:
    configured = True

    def __init__(self, output=None, error=None):
        self.output = output or successful_proposal()
        self.error = error
        self.calls = 0

    async def analyze(self, turns, candidates, check):
        self.calls += 1
        await asyncio.sleep(0)
        if self.error:
            raise self.error
        return "gemini/fake-model", check(json.dumps(self.output, ensure_ascii=False))


def install(store):
    record = behavior_record()
    record["evaluation"].update(ruleVersion="rf-v3", recognitionWindowMs=10000,
        responseBehavior=ResponseBehaviorEvaluation().model_dump(mode="json"), responseBehaviorScore=None, totalScore=None)
    path = store.directory(record["trainingId"]) / "record.json"
    write_json(path, record)
    return record, path


async def drain(store, training_id):
    for _ in range(20):
        await store.status(training_id)
        jobs = list(store.evaluation_tasks.values()) + list(store.behavior_tasks.values())
        if not jobs:
            return
        await asyncio.gather(*jobs)
        await asyncio.sleep(0)
    raise AssertionError("Jobs did not settle")


def test_persists_sixty_total_and_never_repeats_successful_job_on_poll_or_retry(tmp_path):
    async def run():
        analyzer = BehaviorAnalyzer()
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        original, path = install(store)
        rf = {key: value for key, value in original["evaluation"].items()
              if key not in ("responseBehavior", "responseBehaviorScore", "totalScore")}
        try:
            await drain(store, original["trainingId"])
            saved = read_json(path)
            evaluation = saved["evaluation"]
            assert evaluation["responseBehaviorScore"] == 60 and evaluation["totalScore"] == 100
            assert {key: value for key, value in evaluation.items() if key in rf} == rf
            for key in ("turns", "redFlagEvents", "buttonPressEvents", "capture"):
                assert saved[key] == original[key]
            for _ in range(3):
                await store.status(original["trainingId"], retry=True)
            assert analyzer.calls == 1
            assert read_json(path) == saved
        finally:
            await store.close()
    asyncio.run(run())


def test_behavior_error_sanitized_and_retry_does_not_rerun_or_erase_rf(tmp_path):
    async def run():
        analyzer = BehaviorAnalyzer(error=RuntimeError("secret-provider-body"))
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        original, path = install(store)
        try:
            await drain(store, original["trainingId"])
            failed = read_json(path)
            evaluation = failed["evaluation"]
            assert evaluation["score"] == 40
            assert evaluation["totalScore"] is evaluation["responseBehaviorScore"] is None
            assert evaluation["responseBehavior"]["code"] == "behavior_provider_error"
            assert evaluation["responseBehavior"]["refusalEvaluation"]["totalEligibleUtterances"] is None
            assert "secret-provider-body" not in path.read_text(encoding="utf-8")
            await store.status(original["trainingId"])
            assert analyzer.calls == 1
            analyzer.error = None
            await asyncio.gather(*(store.status(original["trainingId"], retry=True) for _ in range(5)))
            await drain(store, original["trainingId"])
            assert read_json(path)["evaluation"]["totalScore"] == 100
            assert analyzer.calls == 2
            assert read_json(path)["redFlagEvents"] == original["redFlagEvents"]
        finally:
            await store.close()
    asyncio.run(run())


def test_restart_resumes_behavior_without_starting_rf_again(tmp_path):
    async def run():
        analyzer = BehaviorAnalyzer()
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        original, path = install(store)
        record = copy.deepcopy(original)
        record["evaluation"]["responseBehavior"]["status"] = "processing"
        write_json(path, record)
        try:
            await asyncio.gather(*(store.status(original["trainingId"]) for _ in range(5)))
            await drain(store, original["trainingId"])
            assert analyzer.calls == 1
            assert read_json(path)["evaluation"]["totalScore"] == 100
        finally:
            await store.close()
    asyncio.run(run())


def test_old_complete_records_are_not_automatically_backfilled(tmp_path):
    async def run():
        analyzer = BehaviorAnalyzer()
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        record = behavior_record()
        path = store.directory(record["trainingId"]) / "record.json"
        write_json(path, record)
        before = path.read_bytes()
        try:
            await store.status(record["trainingId"], retry=True)
            assert analyzer.calls == 0 and path.read_bytes() == before
        finally:
            await store.close()
    asyncio.run(run())


def test_capture_error_blocks_behavior_without_destroying_existing_rf(tmp_path):
    async def run():
        analyzer = BehaviorAnalyzer()
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        original, path = install(store)
        original["capture"]["issues"] = ["trainee_alignment_ambiguous"]
        write_json(path, original)
        try:
            await drain(store, original["trainingId"])
            saved = read_json(path)
            assert analyzer.calls == 0
            assert saved["evaluation"]["score"] == 40
            assert saved["evaluation"]["responseBehavior"]["status"] == "input_incomplete"
        finally:
            await store.close()
    asyncio.run(run())


def test_behavior_save_failure_is_visible_without_replacing_rf_and_can_retry(tmp_path, monkeypatch):
    async def run():
        analyzer = BehaviorAnalyzer()
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        original, path = install(store)
        real_write = write_json

        def fail_completed_save(target, value):
            if value.get("evaluation", {}).get("responseBehavior", {}).get("status") == "complete":
                raise OSError("private disk detail")
            real_write(target, value)

        monkeypatch.setattr("record_store.write_json", fail_completed_save)
        try:
            await store.status(original["trainingId"])
            with pytest.raises(OSError):
                await store.behavior_tasks[original["trainingId"]]
            await asyncio.sleep(0)
            state = (await store.status(original["trainingId"]))["record"]["evaluation"]
            assert state["score"] == 40
            assert state["responseBehavior"]["code"] == "behavior_processing_failed"
            assert "private disk detail" not in json.dumps(state)
            monkeypatch.setattr("record_store.write_json", real_write)
            await store.status(original["trainingId"], retry=True)
            await drain(store, original["trainingId"])
            assert read_json(path)["evaluation"]["totalScore"] == 100
        finally:
            await store.close()
    asyncio.run(run())


def test_cancelled_job_remains_resumable_and_does_not_turn_into_zero(tmp_path):
    async def run():
        entered = asyncio.Event()

        class WaitingAnalyzer(BehaviorAnalyzer):
            async def analyze(self, turns, candidates, check):
                entered.set()
                await asyncio.Event().wait()

        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=WaitingAnalyzer())
        original, path = install(store)
        await store.status(original["trainingId"])
        await asyncio.wait_for(entered.wait(), 3)
        await store.close()
        pending = read_json(path)["evaluation"]
        assert pending["score"] == 40
        assert pending["responseBehavior"]["status"] == "not_started"
        assert pending["responseBehaviorScore"] is pending["totalScore"] is None
        replacement = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=BehaviorAnalyzer())
        try:
            await drain(replacement, original["trainingId"])
            assert read_json(path)["evaluation"]["totalScore"] == 100
        finally:
            await replacement.close()
    asyncio.run(run())


def test_partial_score_survives_retry_processing_and_a_later_provider_failure(tmp_path):
    async def run():
        bad = successful_proposal()
        bad["traineeAssessments"][0]["refusals"][0]["quote"] = "원문에 없는 거절"
        analyzer = BehaviorAnalyzer(output=bad)
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=analyzer)
        original, path = install(store)
        try:
            await drain(store, original["trainingId"])
            first = read_json(path)["evaluation"]
            assert first["score"] == 40
            assert first["responseBehavior"]["suspicionExpression"]["score"] == 20
            assert first["responseBehavior"]["refusalEvaluation"]["totalEligibleUtterances"] is None
            analyzer.error = RuntimeError("private")
            retry = await store.status(original["trainingId"], retry=True)
            assert retry["record"]["evaluation"]["responseBehavior"]["suspicionExpression"]["score"] == 20
            await drain(store, original["trainingId"])
            assert read_json(path)["evaluation"]["responseBehavior"]["suspicionExpression"]["score"] == 20
            analyzer.error = None
            analyzer.output = successful_proposal()
            await store.status(original["trainingId"], retry=True)
            await drain(store, original["trainingId"])
            assert read_json(path)["evaluation"]["totalScore"] == 100
        finally:
            await store.close()
    asyncio.run(run())


def test_calculation_error_in_rf_counts_preserves_normal_behavior_scores(tmp_path):
    async def run():
        store = RecordStore(Settings(data_dir=tmp_path), behavior_analyzer=BehaviorAnalyzer())
        original, path = install(store)
        original["evaluation"]["foundSegments"] = 3
        write_json(path, original)
        try:
            await drain(store, original["trainingId"])
            value = read_json(path)["evaluation"]
            assert value["code"] == "evaluation_calculation_error"
            assert value["score"] is value["totalSegments"] is value["foundSegments"] is None
            assert value["responseBehavior"]["suspicionExpression"]["score"] == 20
            assert value["responseBehavior"]["refusalEvaluation"]["score"] == 40
            assert value["totalScore"] is None
        finally:
            await store.close()
    asyncio.run(run())


def test_rf_retry_failure_preserves_previously_verified_behavior_components(tmp_path):
    async def run():
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=Analyzer(error=RuntimeError("private")))
        original, path = install(store)
        behavior = validate_and_score_behavior(original, successful_proposal(original))
        original["evaluation"].update(status="not_started", scoreStatus="pending", score=None,
            totalSegments=None, foundSegments=None, falsePositiveCount=None,
            responseBehavior=behavior, responseBehaviorScore=60, totalScore=None)
        write_json(path, original)
        try:
            await drain(store, original["trainingId"])
            saved = read_json(path)["evaluation"]
            assert saved["status"] == "error" and saved["score"] is None
            assert saved["responseBehavior"]["suspicionExpression"]["score"] == 20
            assert saved["responseBehavior"]["refusalEvaluation"]["score"] == 40
            assert saved["responseBehaviorScore"] == 60 and saved["totalScore"] is None
        finally:
            await store.close()
    asyncio.run(run())
