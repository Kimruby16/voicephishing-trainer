"""Durable call storage and independently persisted post-call evaluation."""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from models import Evaluation, FinishRequest, ResponseBehaviorEvaluation, TrainingRecord
from evaluation import EvaluationFailure, GeminiAnalyzer, prepare_turns, response_score_without_analysis, validate_and_score
from response_behavior import (GeminiBehaviorAnalyzer, combine_behavior, component_error,
                               evaluate_behavior_components, prepare_behavior_input, total_score)
from scoring import ScoreCalculationError
from settings import AGENT_FINISH_POLL_MS, Settings, caller_info, scenario_info
from text_models import litellm


logger = logging.getLogger(__name__)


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


# 방을 만들 때 my-agent에 넘기는 값. 훈련 후 자세히 보기도 같은 모양으로 다시 만든다.
def job_metadata(scenario, training_id, prompts):
    return {"scenarioId": scenario["scenarioId"], "trainingId": training_id,
            "prompts": prompts, "structured_output": scenario["structured_output"]}


class RecordStore:
    def __init__(self, settings: Settings, analyzer=None, behavior_analyzer=None):
        self.root = settings.data_dir.resolve()
        self.tasks = {}
        self.locks = {}
        self.evaluation_tasks = {}
        self.evaluation_errors = {}
        self.behavior_tasks = {}
        self.behavior_errors = {}
        self.settings = settings
        self.analyzer = analyzer if analyzer is not None else GeminiAnalyzer(settings)
        self.behavior_analyzer = behavior_analyzer if behavior_analyzer is not None else GeminiBehaviorAnalyzer(settings)

    def directory(self, training_id):
        canonical = str(UUID(str(training_id)))
        if canonical != str(training_id).lower():
            raise ValueError("Invalid training ID")
        directory = self.root / canonical
        if directory.resolve().parent != self.root:
            raise ValueError("Invalid record path")
        return directory

    # scenario: 이 통화의 시나리오 파일. 기록에는 실제 수법·발신 번호가 남는다.
    # prompts: with_profile로 이름·생년월일을 붙인 지시문.
    # fallback: 요청한 시나리오 대신 기본 시나리오로 바꿨으면 그 이유. 원래 ID와 함께 남겨 어떤 시나리오였는지 따라간다.
    async def create(self, request, scenario, prompts, fallback=None):
        training_id, token = str(uuid4()), secrets.token_hex(32)
        # profile·birthUse: 생년월일을 캐내는 시나리오에서 훈련자가 진짜 생년월일을 말했는지 비교할 때 쓴다.
        # jobMetadata: 받기 뒤 방을 만들 때 에이전트에 넘길 값. 수신 화면에서 미리 만들어 두고, 방을 만들면 지운다.
        session = {"trainingId": training_id, "userId": str(request.userId or uuid4()),
                   "client": request.client.model_dump() if request.client else None,
                   "scenario": scenario_info(scenario), "caller": caller_info(scenario), "tokenHash": digest(token),
                   "profile": request.profile.model_dump() if request.profile else None,
                   "birthUse": scenario.get("birthUse", "target"), "createdAtUnixMs": unix_ms(),
                   "jobMetadata": json.dumps(job_metadata(scenario, training_id, prompts))}
        if fallback:
            session |= {"requestedScenarioId": request.scenarioId, "fallbackReason": fallback}
        await asyncio.to_thread(write_json, self.directory(training_id) / "session.json", session)
        return training_id, token

    async def cancel(self, training_id):
        directory = self.directory(training_id)
        path = directory / "session.json"

        def remove_record():
            session = read_json(path)
            if session is None:
                raise FileNotFoundError(path)
            # 이전 버전은 입장권을 발급할 때 room.json을 남기지 않았다.
            if ("jobMetadata" not in session or (directory / "room.json").exists()
                    or (directory / "finish.json").exists()):
                raise ValueError("이미 시작한 훈련입니다.")
            remove_json(path)
            try:
                _sharing_retry(directory.rmdir)
            except OSError:
                write_json(path, session)
                raise

        async with self.locks.setdefault(training_id, asyncio.Lock()):
            await asyncio.to_thread(remove_record)
        # 지운 기록은 다시 쓰이지 않으므로 받지 않은 전화마다 잠금이 쌓이지 않게 뺀다.
        self.locks.pop(training_id, None)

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
        capture = request.capture
        if capture and not lower <= capture.startedAtUnixMs <= request.endedAtUnixMs:
            raise ValueError("통화 시작 시각을 확인해 주세요.")
        directory = self.directory(training_id)
        payload = request.model_dump(mode="json", exclude={"capture"})
        async with self.locks.setdefault(training_id, asyncio.Lock()):
            # 인증 직후 취소된 훈련의 디렉터리를 다시 만들지 않는다.
            if not await asyncio.to_thread((directory / "session.json").exists):
                raise FileNotFoundError(directory / "session.json")
            existing = await asyncio.to_thread(read_json, directory / "finish.json")
            if existing is not None and existing != payload:
                raise ValueError("이미 다른 종료 기록이 저장되어 있습니다.")
            # finish.json보다 먼저 써야 finish.json만 본 결과 조회가 capture_missing으로 끝나지 않는다.
            if capture and await asyncio.to_thread(read_json, directory / "capture.json") is None:
                turns = capture.model_dump(mode="json")["turns"]
                caller_spoke = any(turn["speaker"] == "C1" for turn in turns)
                await asyncio.to_thread(write_json, directory / "capture.json", {
                    # 발신자 말이 없으면 평가할 수 없으므로 기록을 partial로 남긴다.
                    "startedAtUnixMs": capture.startedAtUnixMs, "turns": turns, "source": "client",
                    "collectedPda": capture.collectedPda,
                    "issues": [] if caller_spoke else ["caller_transcript_missing"],
                    "callers": [{**session["caller"], "joinedAtMs": 0}] if caller_spoke else []})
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
            source = await asyncio.to_thread(read_json, directory / "capture.json")
            if source is None:
                logger.warning("통화 기록 %s: capture_missing", training_id)
                await asyncio.to_thread(write_json, directory / "error.json", {
                    "code": "capture_missing", "error": "통화 전사를 받지 못했습니다. 통화를 다시 진행해 주세요."})
                return
            session = await asyncio.to_thread(read_json, directory / "session.json")
            finished = await asyncio.to_thread(read_json, directory / "finish.json")
            result = build_record(session, source, finished)
            if not self.analyzer.configured:
                logger.warning("통화 평가 %s: evaluation_not_configured", training_id)
                result["evaluation"] = Evaluation(status="not_configured", scoreStatus="unavailable",
                    code="evaluation_not_configured", error="서버의 평가 모델과 API 키 설정을 확인한 뒤 다시 평가해 주세요.").model_dump(mode="json")
            await asyncio.to_thread(write_json, directory / "record.json", result)
            if result["evaluation"]["status"] == "not_started":
                self.schedule_evaluation(training_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Do not return source data, file paths, or provider credentials in errors.
            logger.warning("통화 기록 %s: record_processing_failed (%s)", training_id, type(error).__name__)
            await asyncio.to_thread(write_json, directory / "error.json", {
                "code": "record_processing_failed", "error": "통화 JSON을 저장하지 못했습니다. 원본 기록을 확인하고 다시 시도해 주세요."})

    async def status(self, training_id, retry=False):
        directory = self.directory(training_id)
        record = await asyncio.to_thread(read_json, directory / "record.json")
        if record:
            # Historical v3 files remain readable and are never rewritten by migration.
            if training_id in self.evaluation_errors:
                record["evaluation"] = Evaluation(status="error", scoreStatus="unavailable",
                    code="evaluation_processing_failed", error="평가 결과를 처리하거나 저장하지 못했습니다. 다시 시도해 주세요.",
                    responseBehavior=record["evaluation"].get("responseBehavior"),
                    responseBehaviorScore=record["evaluation"].get("responseBehaviorScore")).model_dump(mode="json")
                if retry:
                    self.evaluation_errors.pop(training_id, None)
            evaluation = record.get("evaluation")
            if record.get("schemaVersion") == 4 and evaluation:
                state = evaluation["status"]
                if retry and state in ("error", "not_configured", "input_incomplete"):
                    async with self.locks.setdefault(training_id, asyncio.Lock()):
                        # Re-read after taking the lock: a concurrent retry may have
                        # already completed while this request was reading the file.
                        record = await asyncio.to_thread(read_json, directory / "record.json")
                        if record["evaluation"]["status"] != "complete" and training_id not in self.evaluation_tasks:
                            previous = record["evaluation"]
                            record["evaluation"] = Evaluation(responseBehavior=previous.get("responseBehavior"),
                                responseBehaviorScore=response_score_without_analysis(record)).model_dump(mode="json")
                            await asyncio.to_thread(write_json, directory / "record.json", record)
                            self.schedule_evaluation(training_id)
                elif state in ("not_started", "processing"):
                    self.schedule_evaluation(training_id)
                elif state == "complete" and evaluation.get("responseBehavior") is not None:
                    # Resume separate behavior jobs saved by older releases.
                    if training_id in self.behavior_errors:
                        evaluation["responseBehavior"] = self.behavior_error_state(
                            "error", "behavior_processing_failed", "대응행동 평가 결과를 저장하지 못했습니다. 다시 시도해 주세요.",
                            previous=evaluation["responseBehavior"])
                        evaluation["responseBehaviorScore"] = evaluation["totalScore"] = None
                    behavior_state = evaluation["responseBehavior"]["status"]
                    if retry and behavior_state in ("error", "not_configured", "input_incomplete"):
                        async with self.locks.setdefault(training_id, asyncio.Lock()):
                            current = await asyncio.to_thread(read_json, directory / "record.json")
                            current_behavior = current["evaluation"].get("responseBehavior")
                            if (training_id not in self.behavior_tasks and current_behavior is not None
                                    and current_behavior["status"] != "complete"):
                                self.behavior_errors.pop(training_id, None)
                                current["evaluation"]["responseBehavior"] = self.behavior_pending_state(current_behavior)
                                current["evaluation"]["responseBehaviorScore"] = current["evaluation"]["totalScore"] = None
                                await asyncio.to_thread(write_json, directory / "record.json", current)
                                record = current
                                self.schedule_behavior(training_id)
                    elif behavior_state in ("not_started", "processing"):
                        self.schedule_behavior(training_id)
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
        tasks = list(self.tasks.values()) + list(self.evaluation_tasks.values()) + list(self.behavior_tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def schedule_evaluation(self, training_id):
        if training_id not in self.evaluation_tasks:
            task = asyncio.create_task(self._evaluate(training_id))
            self.evaluation_tasks[training_id] = task
            def done(completed):
                self.evaluation_tasks.pop(training_id, None)
                if not completed.cancelled() and completed.exception() is not None:
                    # Disk failure can prevent even an error from being persisted.
                    # Surface a sanitized error until explicit retry or restart.
                    self.evaluation_errors[training_id] = True
            task.add_done_callback(done)

    async def _evaluate(self, training_id):
        path = self.directory(training_id) / "record.json"
        record = await asyncio.to_thread(read_json, path)
        if not record or record.get("schemaVersion") != 4 or not record.get("evaluation"):
            return
        if record["evaluation"]["status"] == "complete":
            return  # Duplicate finish/retry/poll never spends another analysis call.
        started, clock = unix_ms(), time.monotonic()
        previous = record["evaluation"]
        state = Evaluation(status="processing", model=self.settings.evaluation_model,
                           startedAt=iso_time(started), responseBehavior=previous.get("responseBehavior"),
                           responseBehaviorScore=response_score_without_analysis(record)).model_dump(mode="json")
        record["evaluation"] = state
        await asyncio.to_thread(write_json, path, record)
        provider_status = answered = None
        try:
            turns = prepare_turns(record)
            if not self.analyzer.configured:
                raise EvaluationFailure("evaluation_not_configured", "서버의 평가 모델과 API 키 설정을 확인한 뒤 다시 평가해 주세요.")
            # 분석기가 모델마다 시간 제한을 두고, 검증(validate_and_score)에 실패한 결과는 다음 모델로 넘어간다.
            answered, (events, result) = await self.analyzer.analyze(
                turns, lambda output: validate_and_score(record, output))
            record["redFlagEvents"] = events
            state.update(result)
        except asyncio.CancelledError:
            # A process shutdown leaves a resumable job, not a fake zero result.
            state.update(status="not_started", scoreStatus="pending")
            record["evaluation"] = state
            await asyncio.to_thread(write_json, path, record)
            raise
        except EvaluationFailure as error:
            status = {"evaluation_input_incomplete": "input_incomplete",
                      "evaluation_not_configured": "not_configured"}.get(error.code, "error")
            state.update(status=status, scoreStatus="unavailable", code=error.code, error=error.message)
        except (asyncio.TimeoutError, TimeoutError, litellm.Timeout):
            state.update(status="error", scoreStatus="unavailable", code="evaluation_timeout",
                         error="평가 제한 시간을 초과했습니다. 다시 시도해 주세요.")
        except litellm.APIConnectionError:
            state.update(status="error", scoreStatus="unavailable", code="evaluation_provider_connection_error",
                         error="평가 서버가 모델 API에 연결하지 못했습니다. 서버 네트워크를 확인한 뒤 다시 평가해 주세요.")
        except Exception as error:
            # Provider bodies can include transcript fragments and credentials.
            provider_status = getattr(error, "status_code", None)
            code, message = {
                401: ("evaluation_provider_auth_error", "평가 모델 API 키 인증에 실패했습니다. 서버의 키 설정을 확인해 주세요."),
                403: ("evaluation_provider_permission_error", "평가 모델 API 접근이 거부됐습니다. 서버의 키 권한을 확인해 주세요."),
                404: ("evaluation_provider_model_not_found", "평가 모델 API에서 모델을 찾지 못했습니다. 서버의 모델 설정을 확인해 주세요."),
                429: ("evaluation_provider_rate_limited", "평가 모델의 요청 한도에 도달했습니다. 잠시 뒤 다시 평가해 주세요."),
                503: ("evaluation_provider_unavailable", "평가 서비스가 일시적으로 응답하지 못했습니다."),
            }.get(provider_status, ("evaluation_provider_error", "평가 요청에 실패했습니다. 다시 시도해 주세요."))
            state.update(status="error", scoreStatus="unavailable", code=code, error=message)
        if state["code"]:
            logger.warning("통화 평가 %s: %s (API 상태 %s)", training_id, state["code"], provider_status)
        # 성공하면 실제로 답한 모델, 실패하면 설정한 모델 목록을 남긴다.
        state.update(model=answered or self.settings.evaluation_model, startedAt=iso_time(started),
                     completedAt=iso_time(unix_ms()), latencyMs=round((time.monotonic() - clock) * 1000))
        record["evaluation"] = state
        validated = TrainingRecord.model_validate(record).model_dump(mode="json")
        await asyncio.to_thread(write_json, path, validated)

    @staticmethod
    def behavior_error_state(status, code, message, previous=None):
        parts = {}
        for name in ("suspicionExpression", "refusalEvaluation"):
            cached = (previous or {}).get(name)
            parts[name] = cached if cached and cached.get("status") == "complete" else component_error(name, status, code, message)
        return combine_behavior(parts["suspicionExpression"], parts["refusalEvaluation"])

    @staticmethod
    def behavior_pending_state(previous=None, status="not_started"):
        result = ResponseBehaviorEvaluation(status=status).model_dump(mode="json")
        for name in ("suspicionExpression", "refusalEvaluation"):
            cached = (previous or {}).get(name)
            if cached and cached.get("status") == "complete":
                result[name] = cached
            else:
                result[name]["status"] = status
        return result

    def schedule_behavior(self, training_id):
        if training_id in self.behavior_tasks:
            return
        task = asyncio.create_task(self._evaluate_behavior(training_id))
        self.behavior_tasks[training_id] = task

        def done(completed):
            self.behavior_tasks.pop(training_id, None)
            if not completed.cancelled() and completed.exception() is not None:
                self.behavior_errors[training_id] = True
        task.add_done_callback(done)

    async def _evaluate_behavior(self, training_id):
        path = self.directory(training_id) / "record.json"
        record = await asyncio.to_thread(read_json, path)
        if not record or record.get("schemaVersion") != 4:
            return
        evaluation = record.get("evaluation")
        if not evaluation or evaluation["status"] != "complete":
            return
        behavior = evaluation.get("responseBehavior")
        if behavior is None or behavior["status"] == "complete":
            return  # Never backfill historical completed records or repeat successes on polling.
        started, clock = unix_ms(), time.monotonic()
        # 성공하면 실제로 답한 모델로 바꾼다.
        model = self.settings.behavior_evaluation_model or self.settings.evaluation_model
        state = self.behavior_pending_state(behavior, "processing")
        state.update(model=model, startedAt=iso_time(started))
        evaluation["responseBehavior"] = state
        evaluation["responseBehaviorScore"] = evaluation["totalScore"] = None
        await asyncio.to_thread(write_json, path, record)
        try:
            if all(state[name]["status"] == "complete" for name in ("suspicionExpression", "refusalEvaluation")):
                state = combine_behavior(state["suspicionExpression"], state["refusalEvaluation"])
            else:
                turns, candidates = prepare_behavior_input(record)
                if not self.behavior_analyzer.configured:
                    raise EvaluationFailure("behavior_not_configured", "서버의 대응행동 평가 설정을 확인해 주세요.")
                pending = state
                model, state = await self.behavior_analyzer.analyze(
                    turns, candidates, lambda output: evaluate_behavior_components(record, output, previous=pending))
        except asyncio.CancelledError:
            evaluation["responseBehavior"] = self.behavior_pending_state(state)
            await asyncio.to_thread(write_json, path, record)
            raise
        except EvaluationFailure as error:
            status = ("input_incomplete" if error.code in ("evaluation_input_incomplete", "behavior_input_incomplete")
                      else "not_configured" if error.code == "behavior_not_configured" else "error")
            state = self.behavior_error_state(status, error.code, error.message, previous=state)
        except (asyncio.TimeoutError, TimeoutError, litellm.Timeout):
            state = self.behavior_error_state("error", "behavior_timeout", "대응행동 평가 제한 시간을 초과했습니다. 다시 시도해 주세요.", previous=state)
        except Exception:
            state = self.behavior_error_state("error", "behavior_provider_error", "대응행동 평가 요청에 실패했습니다. 다시 시도해 주세요.", previous=state)
        state.update(model=model, startedAt=iso_time(started), completedAt=iso_time(unix_ms()),
                     latencyMs=round((time.monotonic() - clock) * 1000))
        evaluation["responseBehavior"] = state
        evaluation["responseBehaviorScore"] = state["score"]
        try:
            evaluation["totalScore"] = total_score(evaluation, state)
        except ScoreCalculationError as error:
            evaluation.update(status="error", scoreStatus="unavailable", code="evaluation_calculation_error", error=str(error),
                score=None, totalSegments=None, foundSegments=None, falsePositiveCount=None, totalScore=None)
        validated = TrainingRecord.model_validate(record).model_dump(mode="json")
        await asyncio.to_thread(write_json, path, validated)


# 전사·시각을 어디서 얻었는지. 앱이 보낸 기록(my-agent 통화)은 LiveKit 전사를 받은 시각이다.
# AGENT_*는 예전 자체 에이전트가 남긴 capture.json을 읽을 때 쓴다.
AGENT_CAPTURE_LABELS = {"callerTranscript": "gemini-live-output", "traineeTranscript": "gemini-live-input",
                        "callerTiming": "agent-playout", "traineeTiming": "local-vad"}
CLIENT_CAPTURE_LABELS = {"callerTranscript": "livekit-transcription", "traineeTranscript": "livekit-transcription",
                         "callerTiming": "client-transcription", "traineeTiming": "client-speaking"}


# 생년월일을 캐내는(target) 시나리오에서 훈련자 말에 진짜 생년월일이 나왔는지.
# 숫자 8자리·6자리("19650312", "650312")와 "65년 3월 12일" 모양만 본다. 한글 숫자("육십오년")는 못 잡는다.
def birth_disclosed(session, turns):
    profile = session.get("profile")
    if not profile or session.get("birthUse") != "target":
        return None
    year, month, day = profile["birth"].split(".")
    spoken = re.compile(rf"(?:{year}|{year[2:]})\s*년\s*0?{int(month)}\s*월\s*0?{int(day)}\s*일")
    for turn in turns:
        text = turn["text"] or ""
        digits = re.sub(r"\D", "", text)
        if turn["speaker"] == "trainee" and (year + month + day in digits or year[2:] + month + day in digits
                                             or spoken.search(text)):
            return True
    return False


def build_record(session, source, finished):
    if not source or not finished or type(source.get("startedAtUnixMs")) is not int:
        raise ValueError("Missing captured timestamps")
    origin = source["startedAtUnixMs"]
    ended_at = finished["endedAtUnixMs"]
    duration = ended_at - origin
    latest_plausible_end = duration + finished["clockUncertaintyMs"] + 250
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
        if end is not None:
            if (finished["endReason"] == "trainee_hangup" and speaker != "trainee"
                    and original.get("playedPrefixVerified") is True and start is not None
                    and start <= duration < end <= latest_plausible_end + AGENT_FINISH_POLL_MS):
                # 예전 자체 에이전트 capture.json용: 에이전트가 /finish를 늦게 봐서 끊은 뒤까지 잰 말을
                # 끊은 시각에서 자른다. 앱이 보내는 capture에는 playedPrefixVerified가 없다.
                end = duration
            if end > latest_plausible_end:
                issues.append("turn_after_hangup")
            elif finished["endReason"] == "completed" and speaker != "trainee":
                # Agent playout completes before its end notification. A slightly
                # early client clock cannot put a played farewell after the call.
                ended_at = max(ended_at, origin + end)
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
              "call": {"startedAt": iso_time(origin), "endedAt": iso_time(ended_at),
                       "localDate": datetime.fromtimestamp(origin / 1000, timezone(timedelta(hours=9))).date().isoformat(),
                       "endReason": finished["endReason"]},
              "turns": [{"seq": index, **turn} for index, turn in enumerate(turns, 1)],
              "buttonPressEvents": buttons, "redFlagEvents": [], "evaluation": Evaluation().model_dump(mode="json"),
              "capture": {"status": "partial" if issues else "complete", "issues": sorted(set(issues)),
                          **(CLIENT_CAPTURE_LABELS if source.get("source") == "client" else AGENT_CAPTURE_LABELS),
                          "buttonClockUncertaintyMs": finished["clockUncertaintyMs"], "devicePlaybackVerified": False},
              "birthDisclosed": birth_disclosed(session, turns), "collectedPda": source.get("collectedPda")}
    return TrainingRecord.model_validate(result).model_dump(mode="json")
