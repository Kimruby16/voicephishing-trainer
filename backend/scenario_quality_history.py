"""Read the saved scenario evaluations for one training session."""
import argparse
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

from scenario_quality import RESULTS_DIR, QualityInputError, read_rf_complete_record, source_input_hash
from models import TrainingRecord
from settings import Settings


class Source(BaseModel):
    trainingId: UUID
    inputHash: str = Field(pattern=r"^[0-9a-f]{64}$")


Score = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]


class Metric(BaseModel):
    score: Score | None


class SavedMetrics(BaseModel):
    C: Metric
    R: Metric
    N: Metric


class SavedRun(BaseModel):
    resultSchemaVersion: Literal[1]
    evaluationId: UUID
    source: Source
    ruleVersion: str
    judgmentSource: str
    model: str | None
    promptVersion: str | None = None
    completedAt: AwareDatetime
    status: str
    totalScore: Score | None
    metrics: SavedMetrics


def current_source(path: Path, training_id: UUID) -> tuple[TrainingRecord | None, str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        record = read_rf_complete_record(raw)
    except FileNotFoundError:
        return None, "record_missing"
    except QualityInputError as exc:
        return None, str(exc)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "unreadable_record"
    if record.trainingId != training_id:
        return None, "training_id_mismatch"
    return record, "available"


def read_history(training_id: UUID, directory: Path, record_path: Path) -> dict:
    record, source_status = current_source(record_path, training_id)
    hashes = {}
    runs = []
    skipped = 0
    try:
        files = list(directory.iterdir())
    except FileNotFoundError:
        files = []
    for path in files:
        if path.suffix != ".json":
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            source = Source.model_validate(raw.get("source") if isinstance(raw, dict) else None)
            if source.trainingId != training_id:
                continue
            run = SavedRun.model_validate(raw)
        except (OSError, ValueError):
            skipped += 1
            continue
        runs.append(run)

    history = []
    for run in sorted(runs, key=lambda item: (item.completedAt, item.evaluationId), reverse=True):
        comparison = "unknown"
        if record is not None:
            if run.ruleVersion not in hashes:
                hashes[run.ruleVersion] = source_input_hash(record, run.ruleVersion)
            comparison = "unchanged" if hashes[run.ruleVersion] == run.source.inputHash else "changed"
        history.append({
            "evaluationId": str(run.evaluationId),
            "completedAt": run.completedAt.isoformat(),
            "status": run.status,
            "scores": {name: value["score"] for name, value in run.metrics.model_dump().items()},
            "totalScore": run.totalScore,
            "sourceComparison": comparison,
            "inputHash": run.source.inputHash,
            "ruleVersion": run.ruleVersion,
            "judgmentSource": run.judgmentSource,
            "model": run.model,
            "promptVersion": run.promptVersion,
        })
    return {"trainingId": str(training_id), "currentSourceStatus": source_status,
            "runs": history, "skippedResultFiles": skipped}


def main() -> int:
    parser = argparse.ArgumentParser(description="훈련 ID의 시나리오 평가 이력과 원본 변경 여부를 조회합니다.")
    parser.add_argument("training_id", type=UUID, metavar="TRAINING_ID")
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR, help="평가 결과 폴더")
    parser.add_argument("--record", type=Path, help="비교할 원본 파일 (기본값은 서버에 저장된 훈련 기록)")
    args = parser.parse_args()
    path = args.record or Settings.from_env().data_dir / str(args.training_id) / "record.json"
    try:
        result = read_history(args.training_id, args.results_dir, path)
    except OSError:
        print(json.dumps({"status": "history_unreadable"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
