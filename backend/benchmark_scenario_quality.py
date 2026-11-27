"""Measure the C/R evaluator on synthetic Korean service dialogues."""
import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path
from statistics import StatisticsError, correlation, mean, pstdev

from models import Turn
from scenario_quality import ANALYSIS_RULE_VERSION
from scenario_quality_analysis import ScenarioQualityAnalyzer, analyze_scenario
from scenario_quality_prompts import PROMPT_VERSION
from scenario_quality_scoring import score_judgments


GOLD_PATH = Path(__file__).with_name("test") / "fixtures" / "scenario_quality_gold_ko.json"
REQUEST_FAILURES = {"model_timeout", "model_request_failed", "input_limit"}


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _prf(expected: set, predicted: set) -> dict:
    matches = len(expected & predicted)
    return {"precision": _ratio(matches, len(predicted)), "recall": _ratio(matches, len(expected)),
            "f1": _ratio(2 * matches, len(expected) + len(predicted))}


def _ranks(values: list[int]) -> list[float]:
    rank_by_value = {}
    preceding = 0
    for value, count in sorted(Counter(values).items()):
        rank_by_value[value] = preceding + (count + 1) / 2
        preceding += count
    return [rank_by_value[value] for value in values]


def _summarize(scored_cases: list[dict]) -> dict:
    expected_c, predicted_c, expected_support, predicted_support = set(), set(), set(), set()
    r_gold, r_model = [], []
    eligible = covered_c = passed = replies = failures = 0
    for case in scored_cases:
        gold = {label["seq"]: label for label in case["labels"]}
        eligible += len(gold)
        for row in case["judgments"]["C"]:
            seq = row["seq"]
            key = (case["id"], seq)
            covered_c += 1
            if gold[seq]["isContradictory"]:
                expected_c.add(key)
                expected_support.update((*key, earlier) for earlier in gold[seq]["supportingSeqs"])
            if row["isContradictory"]:
                predicted_c.add(key)
                predicted_support.update((*key, item["seq"]) for item in row["evidence"] if item["seq"] < seq)
        for row in case["judgments"]["R"]:
            r_gold.append(gold[row["seq"]]["rScore"])
            r_model.append(row["score"])

        analysis = case["analysis"]
        requests = list(analysis["R"]["turns"])
        for turn in analysis["C"]["turns"]:
            requests.extend(turn["pairs"])
            requests.append(turn["projectChecks"])
        for request in requests:
            if request.get("code") in REQUEST_FAILURES:
                failures += 1
                continue
            replies += 1
            passed += request["status"] == "complete"

    errors = [abs(actual - expected) for actual, expected in zip(r_model, r_gold, strict=True)]
    try:
        spearman = correlation(_ranks(r_model), _ranks(r_gold))
    except StatisticsError:
        spearman = None
    return {
        "C": {**_prf(expected_c, predicted_c), "evidence": _prf(expected_support, predicted_support),
              "validatedTurns": covered_c, "coverage": _ratio(covered_c, eligible)},
        "R": {"exactAgreement": _ratio(errors.count(0), len(errors)), "mae": mean(errors) if errors else None,
              "spearman": spearman, "validatedTurns": len(errors), "coverage": _ratio(len(errors), eligible)},
        "outputValidation": {"passedReplies": passed, "receivedReplies": replies, "requestFailures": failures,
                             "jsonValidationPassRate": _ratio(passed, replies)},
        "targetTurns": eligible,
        "caseScores": {case["id"]: case["scores"] for case in scored_cases},
    }


def _repeat_deviation(values: list[float | None]) -> float | None:
    return pstdev(values) if len(values) > 1 and all(value is not None for value in values) else None


async def benchmark(cases: list[dict], analyzer: ScenarioQualityAnalyzer, repeats: int) -> dict:
    runs = []
    for _ in range(repeats):
        scored_cases = []
        for case in cases:
            turns = [Turn(startMs=None, endMs=None, **turn) for turn in case["turns"]]
            targets = [turn.seq for turn in turns if turn.speaker != "trainee"]
            judgments, analysis = await analyze_scenario(turns, targets, analyzer)
            scored = score_judgments(targets, judgments, source_turns=turns)
            scored_cases.append({**case, "judgments": judgments, "analysis": analysis,
                                 "scores": {metric: scored["metrics"][metric]["score"] for metric in ("C", "R")}})
        runs.append(_summarize(scored_cases))
    repeat_stddev = {
        case["id"]: {metric: _repeat_deviation([run["caseScores"][case["id"]][metric] for run in runs])
                     for metric in ("C", "R")}
        for case in cases
    }
    return {"model": analyzer.model, "ruleVersion": ANALYSIS_RULE_VERSION, "promptVersion": PROMPT_VERSION,
            "runs": runs, "caseScoreStdDev": repeat_stddev}


def main() -> int:
    parser = argparse.ArgumentParser(description="합성 한국어 안내 대화로 C·R 의미 판정을 검증합니다.")
    parser.add_argument("--model", help="평가 모델 이름 (기본값은 SCENARIO_QUALITY_MODEL)")
    parser.add_argument("--repeats", type=int, default=1, help="같은 대화를 반복 평가할 횟수")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")
    analyzer = ScenarioQualityAnalyzer.from_env(args.model)
    if not analyzer.configured:
        print(json.dumps({"status": "model_not_configured", "model": analyzer.model}))
        return 1
    cases = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    result = asyncio.run(benchmark(cases, analyzer, args.repeats))
    print(json.dumps(result, allow_nan=False))
    return 0 if all(run[metric]["coverage"] == 1 for metric in ("C", "R") for run in result["runs"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
