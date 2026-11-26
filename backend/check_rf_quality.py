"""Opt-in model quality check against synthetic, manually labelled Korean samples."""
import argparse
import asyncio
import json
import time
from pathlib import Path

from dotenv import load_dotenv
from google.genai.errors import APIError

from evaluation import EvaluationFailure, GeminiAnalyzer, validate_and_score
from record_store import iso_time, write_json
from settings import BACKEND, CALLER, Settings


async def check(samples, settings, *, stop_on_quota=False):
    analyzer = GeminiAnalyzer(settings)
    if not analyzer.configured:
        raise SystemExit("GOOGLE_API_KEY와 RF_EVALUATION_MODEL 설정을 확인해 주세요.")
    results = []
    for sample in samples:
        started = time.monotonic()
        result = {"id": sample["id"], "model": settings.evaluation_model}
        record = {"turns": sample["turns"], "callers": [{**CALLER, "joinedAtMs": 0}],
                  "capture": {"issues": []}, "buttonPressEvents": [],
                  "call": {"startedAt": iso_time(0), "endReason": "completed",
                           "endedAt": iso_time(max(turn["endMs"] for turn in sample["turns"]))}}
        try:
            output = await analyzer.analyze(sample["turns"])
            events, evaluation = validate_and_score(record, output)
            actual = {(event["rfCode"], event["countAtSeq"]) for event in events}
            expected = {(event["rfCode"], event["countAtSeq"]) for event in sample["expectedRedFlags"]}
            recognition = {(event["traineeSeq"], event["kind"]) for event in evaluation["recognitionEvents"]}
            expected_recognition = {(event["seq"], event["kind"]) for event in sample["expectedRecognition"]}
            result.update(status="complete", missedRF=sorted(expected - actual), falseRF=sorted(actual - expected),
                missedRecognition=sorted(expected_recognition - recognition),
                falseRecognition=sorted(recognition - expected_recognition))
        except EvaluationFailure as error:
            result.update(status="error", code=error.code)
        except TimeoutError:
            result.update(status="error", code="evaluation_timeout")
        except APIError as error:
            if stop_on_quota and error.code == 429:
                raise
            result.update(status="error", code="evaluation_provider_error")
        except Exception:
            result.update(status="error", code="evaluation_provider_error")
        result["latencyMs"] = round((time.monotonic() - started) * 1000)
        results.append(result)
    return {"model": settings.evaluation_model, "cases": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True,
                        help="Make real, potentially billable Gemini requests: one per sample.")
    parser.add_argument("--samples", type=Path, default=BACKEND / "test/fixtures/rf_quality_cases.json")
    parser.add_argument("--output", type=Path, default=BACKEND / "data/rf-quality-report.json")
    args = parser.parse_args()
    load_dotenv(BACKEND / ".env")
    samples = json.loads(args.samples.read_text(encoding="utf-8"))
    report = asyncio.run(check(samples, Settings.from_env()))
    write_json(args.output, report)
    print(f"Report saved: {args.output}")
