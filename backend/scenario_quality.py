"""Run a manually requested scenario-quality evaluation on a saved recording."""
import argparse
import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from models import TrainingRecord
from record_store import write_json
from scenario_quality_analysis import ScenarioQualityAnalyzer, analyze_scenario
from scenario_quality_prompts import PROMPT_VERSION
from scenario_quality_scoring import score_judgments


RESULTS_DIR = Path(__file__).resolve().parent / "data" / "scenario-quality"
RULE_VERSION = "scenario-quality-v1-draft"
ANALYSIS_RULE_VERSION = "scenario-quality-v2-cr"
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


def save_result(directory: Path, record: TrainingRecord, result: dict, started_at: str, *,
                judgment_source: str = "mock", model: str | None = None) -> dict:
    evaluation_id = str(uuid4())
    rule_version = ANALYSIS_RULE_VERSION if model is not None else RULE_VERSION
    document = {
        **result,
        "resultSchemaVersion": 1,
        "evaluationId": evaluation_id,
        "source": {
            "trainingId": str(record.trainingId),
            "schemaVersion": record.schemaVersion,
            "scenario": record.scenario.model_dump(),
            "rfRuleVersion": record.evaluation.ruleVersion,
            "inputHash": source_input_hash(record, rule_version),
        },
        "ruleVersion": rule_version,
        "judgmentSource": judgment_source,
        "model": model,
        "promptVersion": PROMPT_VERSION if model is not None else None,
        "startedAt": started_at,
        "completedAt": datetime.now(timezone.utc).isoformat(),
    }
    path = directory / f"{evaluation_id}.json"
    write_json(path, document)
    return {**document, "resultPath": str(path.resolve())}


def evaluate_selected(record: TrainingRecord, judgments_path: Path | None, *,
                      analyzer: ScenarioQualityAnalyzer | None = None) -> dict:
    evaluation_requested = judgments_path is not None or analyzer is not None
    try:
        check_transcript(record)
    except QualityInputError as exc:
        code = str(exc)
        if code == "no_targets":
            result = {"status": code, "callerUtteranceCount": 0, "callerTurnSeqs": []}
            if evaluation_requested:
                result.update(score_judgments([], None))
            return result
        if not evaluation_requested:
            return {"status": code}
        return {"status": "input_incomplete", "code": code, "totalScore": None,
                "metrics": {k: {"status": "input_incomplete", "score": None} for k in ("C", "R", "N")}}

    seqs = caller_turn_seqs(record)
    result = {"status": "record_selected", "trainingId": str(record.trainingId),
              "callerUtteranceCount": len(seqs), "callerTurnSeqs": seqs}
    if not evaluation_requested:
        return result
    imported = None
    unreadable = False
    if judgments_path is not None:
        try:
            imported = json.loads(judgments_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            unreadable = True
    if analyzer is None:
        if unreadable:
            return {**result, **score_judgments(seqs, None), "code": "unreadable_judgments"}
        return {**result, **score_judgments(seqs, imported, source_turns=record.turns)}

    judgments, analysis = asyncio.run(analyze_scenario(record.turns, seqs, analyzer))
    if isinstance(imported, dict):
        judgments["N"] = imported.get("N")
    result.update(score_judgments(seqs, judgments, source_turns=record.turns))
    result["analysis"] = analysis
    n = result["metrics"]["N"]
    if judgments_path is None:
        n.update(status="not_evaluated")
        n.pop("code", None)
    elif unreadable:
        n["code"] = "unreadable_judgments"
    for metric, details in analysis.items():
        item = result["metrics"][metric]
        if "code" in details:
            item.update(code=details["code"], evaluatedCount=None)
            item.pop("errors", None)
        elif "errors" in item:
            failed = {turn["seq"]: turn["code"] for turn in details["turns"] if turn["status"] == "error"}
            for error in item["errors"]:
                if error["code"] == "missing_seq" and error["seq"] in failed:
                    error["code"] = failed[error["seq"]]
            item["code"] = item["errors"][0]["code"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="RF가 완료된 기록의 시나리오 품질을 사후 평가합니다.")
    parser.add_argument("record", type=Path, help="서버에 저장된 record.json 경로")
    parser.add_argument("--analyze", action="store_true", help="설정된 텍스트 모델로 C·R을 판정합니다.")
    parser.add_argument("--model", help="--analyze에 사용할 모델 이름 (기본값은 SCENARIO_QUALITY_MODEL)")
    parser.add_argument("--judgments", type=Path,
                        help="원문 근거가 있는 판정 JSON 경로 (--analyze와 함께 쓰면 N을 읽음)")
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR, help="실행별 평가 JSON 저장 폴더")
    args = parser.parse_args()
    if args.model and not args.analyze:
        parser.error("--model requires --analyze")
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
    analyzer = ScenarioQualityAnalyzer.from_env(args.model) if args.analyze else None
    result = evaluate_selected(record, args.judgments, analyzer=analyzer)
    if args.judgments is not None or analyzer is not None:
        source = "mock"
        if analyzer is not None:
            source = "model+file" if args.judgments is not None else "model"
        try:
            result = save_result(args.results_dir, record, result, started_at, judgment_source=source,
                                 model=analyzer.model if analyzer is not None else None)
        except (OSError, UnicodeError):
            print(json.dumps({**result, "evaluationStatus": result["status"], "status": "save_failed"}))
            return 1
    print(json.dumps(result))
    cr_complete = (analyzer is not None and args.judgments is None and result["status"] == "partial"
                   and all(result["metrics"][key]["status"] == "complete" for key in ("C", "R")))
    return 0 if result["status"] in {"record_selected", "complete"} or cr_complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
