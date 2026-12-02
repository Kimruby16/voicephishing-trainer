"""Opt-in model quality check against synthetic, manually labelled Korean samples."""
import argparse
import asyncio
import json
import time
from pathlib import Path

from dotenv import load_dotenv

from evaluation import EvaluationFailure, GeminiAnalyzer, validate_and_score
from record_store import iso_time, write_json
from settings import BACKEND, CALLER, Settings
from text_models import litellm


async def check(samples, settings, *, stop_on_quota=False):
    analyzer = GeminiAnalyzer(settings)
    if not analyzer.configured:
        raise SystemExit("RF_EVALUATION_MODEL과 모델 공급자 키 설정을 확인해 주세요.")
    results = []
    for sample in samples:
        started = time.monotonic()
        result = {"id": sample["id"], "model": settings.evaluation_model}
        record = {"turns": sample["turns"], "callers": [{**CALLER, "joinedAtMs": 0}],
                  "capture": {"issues": []}, "buttonPressEvents": [],
                  "call": {"startedAt": iso_time(0), "endReason": "completed",
                           "endedAt": iso_time(max(turn["endMs"] for turn in sample["turns"]))}}
        try:
            # 모델 목록을 적었으면 실제로 답한 모델을 사례마다 남긴다. 한 모델만 비교하려면 RF_EVALUATION_MODEL에 하나만 적는다.
            result["model"], (events, evaluation) = await analyzer.analyze(
                sample["turns"], lambda output: validate_and_score(record, output))
            actual = {(event["rfCode"], event["countAtSeq"]) for event in events}
            expected = {(event["rfCode"], event["countAtSeq"]) for event in sample["expectedRedFlags"]}
            recognition = {(event["traineeSeq"], event["kind"]) for event in evaluation["recognitionEvents"]}
            expected_recognition = {(event["seq"], event["kind"]) for event in sample["expectedRecognition"]}
            result.update(status="complete", missedRF=sorted(expected - actual), falseRF=sorted(actual - expected),
                missedRecognition=sorted(expected_recognition - recognition),
                falseRecognition=sorted(recognition - expected_recognition))
        except EvaluationFailure as error:
            result.update(status="error", code=error.code)
        except (asyncio.TimeoutError, TimeoutError, litellm.Timeout):
            result.update(status="error", code="evaluation_timeout")
        except Exception as error:
            if stop_on_quota and getattr(error, "status_code", None) == 429:
                raise
            result.update(status="error", code="evaluation_provider_error")
        result["latencyMs"] = round((time.monotonic() - started) * 1000)
        results.append(result)
    return {"model": settings.evaluation_model, "cases": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True,
                        help="Make real, potentially billable model requests (one per sample).")
    parser.add_argument("--samples", type=Path, default=BACKEND / "test/fixtures/rf_quality_cases.json")
    parser.add_argument("--output", type=Path, default=BACKEND / "data/rf-quality-report.json")
    args = parser.parse_args()
    load_dotenv(BACKEND / ".env")
    samples = json.loads(args.samples.read_text(encoding="utf-8"))
    report = asyncio.run(check(samples, Settings.from_env()))
    write_json(args.output, report)
    print(f"Report saved: {args.output}")
