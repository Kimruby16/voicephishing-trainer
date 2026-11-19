"""Input gate for a manually requested scenario-quality evaluation."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from models import TrainingRecord
from record_store import write_json
from scenario_quality_scoring import score_judgments


RESULTS_DIR = Path(__file__).resolve().parent / "data" / "scenario-quality"
RULE_VERSION = "scenario-quality-v1-draft"
TRANSCRIPT_ISSUES = {"unknown_speaker", "transcript_missing", "caller_transcript_missing"}


class QualityInputError(ValueError):
    """A stable reason why the selected recording cannot enter evaluation."""


def caller_turn_seqs(record: TrainingRecord) -> list[int]:
    """Return one original seq per registered caller turn, in transcript order."""
    caller_ids = {caller.callerId for caller in record.callers}
    return [turn.seq for turn in record.turns if turn.speaker in caller_ids]


def read_rf_complete_record(raw: dict) -> TrainingRecord:
    if not isinstance(raw, dict) or type(raw.get("schemaVersion")) is not int or raw["schemaVersion"] != 4:
        raise QualityInputError("unsupported_schema")
    try:
        record = TrainingRecord.model_validate(raw)
    except ValidationError:
        raise QualityInputError("invalid_record") from None

    rf_status = record.evaluation.status if record.evaluation else "not_started"
    if rf_status != "complete":
        raise QualityInputError(f"rf_{rf_status}")
    if "redFlagEvents" not in raw:
        raise QualityInputError("missing_rf_results")
    return record


def check_transcript(record: TrainingRecord) -> None:
    caller_ids = {caller.callerId for caller in record.callers}
    if (len(caller_ids) != len(record.callers) or "trainee" in caller_ids
            or any(not speaker.strip() for speaker in caller_ids)):
        raise QualityInputError("invalid_caller_ids")
    if TRANSCRIPT_ISSUES.intersection(record.capture.issues):
        raise QualityInputError("input_incomplete")
    previous_seq = 0
    for turn in record.turns:
        if turn.seq <= previous_seq:
            raise QualityInputError("invalid_turn_order")
        previous_seq = turn.seq
        if turn.speaker != "trainee" and turn.speaker not in caller_ids:
            raise QualityInputError("unknown_speaker")
        if not turn.text or not turn.text.strip():
            raise QualityInputError("input_incomplete")
    if not caller_turn_seqs(record):
        raise QualityInputError("no_targets")


def select_record(raw: dict) -> TrainingRecord:
    record = read_rf_complete_record(raw)
    check_transcript(record)
    return record


def source_input_hash(record: TrainingRecord, rule_version: str) -> str:
    snapshot = {
        "schemaVersion": record.schemaVersion,
        "scenario": record.scenario.model_dump(),
        "callers": sorted([(c.callerId, c.persona) for c in record.callers]),
        "turns": [turn.model_dump() for turn in record.turns],
        "endReason": record.call.endReason,
        "transcriptIssues": sorted(TRANSCRIPT_ISSUES.intersection(record.capture.issues)),
        "rfRuleVersion": record.evaluation.ruleVersion,
        "redFlagEvents": [event.model_dump() for event in sorted(record.redFlagEvents, key=lambda e: e.eventId)],
        "ruleVersion": rule_version,
    }
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def save_result(directory: Path, record: TrainingRecord, result: dict, started_at: str) -> dict:
    evaluation_id = str(uuid4())
    document = {
        **result,
        "resultSchemaVersion": 1,
        "evaluationId": evaluation_id,
        "source": {
            "trainingId": str(record.trainingId),
            "schemaVersion": record.schemaVersion,
            "scenario": record.scenario.model_dump(),
            "rfRuleVersion": record.evaluation.ruleVersion,
            "inputHash": source_input_hash(record, RULE_VERSION),
        },
        "ruleVersion": RULE_VERSION,
        "judgmentSource": "mock",
        "model": None,
        "promptVersion": None,
        "startedAt": started_at,
        "completedAt": datetime.now(timezone.utc).isoformat(),
    }
    path = directory / f"{evaluation_id}.json"
    write_json(path, document)
    return {**document, "resultPath": str(path.resolve())}


def evaluate_selected(record: TrainingRecord, judgments_path: Path | None) -> dict:
    try:
        check_transcript(record)
    except QualityInputError as exc:
        code = str(exc)
        if code == "no_targets":
            result = {"status": code, "callerUtteranceCount": 0, "callerTurnSeqs": []}
            if judgments_path is not None:
                result.update(score_judgments([], None))
            return result
        if judgments_path is None:
            return {"status": code}
        return {"status": "input_incomplete", "code": code, "totalScore": None,
                "metrics": {k: {"status": "input_incomplete", "score": None} for k in ("C", "R", "N")}}

    seqs = caller_turn_seqs(record)
    result = {"status": "record_selected", "trainingId": str(record.trainingId),
              "callerUtteranceCount": len(seqs), "callerTurnSeqs": seqs}
    if judgments_path is None:
        return result
    try:
        judgments = json.loads(judgments_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {**result, **score_judgments(seqs, None), "code": "unreadable_judgments"}
    return {**result, **score_judgments(seqs, judgments, source_turns=record.turns)}


def main() -> int:
    parser = argparse.ArgumentParser(description="선택한 훈련 기록의 RF 상태와 평가 대상 발언을 확인합니다.")
    parser.add_argument("record", type=Path, help="서버에 저장된 record.json 경로")
    parser.add_argument("--judgments", type=Path, help="각 판정에 evidence 인용 목록(seq, speaker, quote)을 포함한 C·R·N JSON 경로")
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR, help="실행별 평가 JSON 저장 폴더")
    args = parser.parse_args()
    started_at = datetime.now(timezone.utc).isoformat()
    try:
        raw = json.loads(args.record.read_text(encoding="utf-8"))
        record = read_rf_complete_record(raw)
    except QualityInputError as exc:
        print(json.dumps({"status": str(exc)}))
        return 1
    except (OSError, UnicodeError, json.JSONDecodeError):
        print(json.dumps({"status": "unreadable_record"}))
        return 1
    result = evaluate_selected(record, args.judgments)
    if args.judgments is not None:
        try:
            result = save_result(args.results_dir, record, result, started_at)
        except (OSError, UnicodeError):
            print(json.dumps({**result, "evaluationStatus": result["status"], "status": "save_failed"}))
            return 1
    print(json.dumps(result))
    return 0 if result["status"] in {"record_selected", "complete"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
