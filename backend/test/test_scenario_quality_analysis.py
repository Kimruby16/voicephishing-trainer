import asyncio
import json
import sys
from types import SimpleNamespace
from uuid import UUID

import pytest

import scenario_quality
from benchmark_scenario_quality import GOLD_PATH, _summarize, benchmark
from models import Turn
from scenario_quality_analysis import ScenarioQualityAnalyzer, analyze_scenario
from scenario_quality_history import read_history
from scenario_quality_scoring import score_judgments
from settings import Settings
from test_scenario_quality_scoring import cited_sample


def cite(turn):
    return {"seq": turn["seq"], "speaker": turn["speaker"], "quote": turn["text"]}


def obvious_reply(kind, data):
    target = data["target"]
    if kind == "CPairProposal":
        past = data["past"]
        conflict = ("두 시" in past["text"] and "세 시" in target["text"]
                    and all("정정" not in turn["text"] for turn in (past, target)))
        return {"isContradictory": conflict, "reason": "시각 관련 판정", "evidence": [cite(past), cite(target)] if conflict else []}
    history = data["history"]
    if kind == "CContextProposal":
        return {"targetQuote": target["text"], "findings": [], "reconciliations": [], "facts": []}
    check = {"status": "not_applicable", "reason": "해당 검사를 적용할 맥락 없음"}
    return {"score": 4, "responseMode": "direct" if history else "opening", "targetQuote": target["text"],
            "reason": "흐름에 연결됨", "contextEvidence": [cite(history[-1])] if history else [],
            "checklist": {key: dict(check) for key in ("questionRecognition", "transitionConnection", "situationReflection")}}


def mock_provider(monkeypatch, answer=obvious_reply):
    import scenario_quality_analysis

    calls = []

    async def completion(**kwargs):
        kind = kwargs["response_format"]["json_schema"]["name"]
        payload = json.loads(kwargs["messages"][1]["content"])
        calls.append((kind, payload))
        reply = answer(kind, payload)
        choice = SimpleNamespace(provider_specific_fields={"native_finish_reason": "STOP"},
                                 message=SimpleNamespace(content=reply if isinstance(reply, str) else json.dumps(reply)))
        return SimpleNamespace(choices=[choice])

    monkeypatch.setattr(scenario_quality_analysis.litellm, "acompletion", completion)
    return ScenarioQualityAnalyzer(Settings(gemini_api_key="test-only"), "test-model"), calls


def gold_cases():
    return json.loads(GOLD_PATH.read_text(encoding="utf-8"))


def case_turns(case):
    turns = [Turn(startMs=None, endMs=None, **turn) for turn in case["turns"]]
    return turns, [turn.seq for turn in turns if turn.speaker != "trainee"]


def test_decompose_pairs_and_prefixes_and_preserve_correction(monkeypatch):
    def respond(kind, data):
        reply = obvious_reply(kind, data)
        if kind == "CContextProposal" and data["target"]["seq"] == 9:
            correction = next(turn for turn in data["history"] if turn["seq"] == 7)
            reply["reconciliations"] = [{"earlierSeq": seq, "reason": "7번 발언에서 정정함",
                                         "contextEvidence": [cite(correction)]} for seq in data["pairContradictions"]]
            reply["facts"] = [{"subject": "토요일 도서관 견학", "attribute": "시작 시각", "value": "오후 세 시",
                               "condition": None, "time": None, "quote": "오후 세 시"}]
        if kind == "RProposal" and data["target"]["seq"] == 9:
            reply["contextEvidence"].append(cite(data["history"][1]))
        return reply

    analyzer, calls = mock_provider(monkeypatch, respond)
    turns, targets = case_turns(gold_cases()[0])
    judgments, analysis = asyncio.run(analyze_scenario(turns, targets, analyzer))
    pairs = [(data["past"]["seq"], data["target"]["seq"]) for kind, data in calls if kind == "CPairProposal"]
    assert pairs == [(earlier, now) for now in targets for earlier in targets if earlier < now]
    for kind, data in calls:
        assert set(data["target"]) == {"seq", "speaker", "text"}
        if kind == "CPairProposal":
            assert set(data) == {"past", "target"}
            assert data["past"]["speaker"] == data["target"]["speaker"]
        else:
            assert [turn["seq"] for turn in data["history"]] == list(range(1, data["target"]["seq"]))
    assert [row["isContradictory"] for row in judgments["C"]] == [False, False, True, False, False]
    row = analysis["C"]["turns"][-1]
    assert row["pairContradictory"] is True and row["projectChecks"]["unresolvedPairSeqs"] == []
    assert row["projectChecks"]["facts"][0]["evidence"] == {"seq": 9, "speaker": "C1", "quote": "오후 세 시"}
    assert row["projectChecks"]["facts"][0]["factId"] == "9:1"
    assert len(row["projectChecks"]["reconciliations"]) == 2
    assert [citation["seq"] for citation in analysis["R"]["turns"][-1]["contextEvidence"]] == [8, 2]
    assert all(row["seq"] in targets for rows in judgments.values() for row in rows)


@pytest.mark.parametrize(("case_index", "target_seq", "kind", "earlier"), [
    (1, 6, "shared_fact", [1]),
    (1, 8, "within_turn", []),
    (3, 5, "multi_turn", [1, 3]),
])
def test_project_contradictions_have_distinct_sources(monkeypatch, case_index, target_seq, kind, earlier):
    def respond(proposal, data):
        reply = obvious_reply(proposal, data)
        target = data["target"]
        if proposal == "CContextProposal" and target["seq"] == target_seq:
            evidence = [cite(target)] + [cite(turn) for turn in data["history"] if turn["seq"] in earlier]
            if kind == "within_turn":
                evidence = [{**cite(target), "quote": quote} for quote in ("반드시 필요합니다", "아무것도 필요하지 않습니다")]
            reply["findings"] = [{"kind": kind, "reason": "발언의 주장이 양립할 수 없음", "evidence": evidence,
                                   "contextEvidence": []}]
        return reply

    analyzer, calls = mock_provider(monkeypatch, respond)
    turns, targets = case_turns(gold_cases()[case_index])
    judgments, analysis = asyncio.run(analyze_scenario(turns, targets, analyzer))
    c = next(row for row in judgments["C"] if row["seq"] == target_seq)
    assert c["isContradictory"] and {citation["seq"] for citation in c["evidence"]} == {target_seq, *earlier}
    details = next(row for row in analysis["C"]["turns"] if row["seq"] == target_seq)
    assert details["pairContradictory"] is False
    assert details["projectChecks"]["findings"][0]["kind"] == kind
    assert all(payload["past"]["speaker"] == payload["target"]["speaker"]
               for proposal, payload in calls if proposal == "CPairProposal")


def test_invalid_model_replies_do_not_turn_into_points(monkeypatch):
    def respond(proposal, data):
        reply = obvious_reply(proposal, data)
        target = data["target"]
        if proposal == "CPairProposal" and data["past"]["seq"] == 1 and target["seq"] == 5:
            reply["evidence"] = [cite(target)]
        if proposal == "RProposal" and target["seq"] == 5:
            reply["contextEvidence"] = [cite(target)]
        if proposal == "RProposal" and target["seq"] == 7:
            reply["score"] = True
        return reply

    analyzer, _ = mock_provider(monkeypatch, respond)
    turns, targets = case_turns(gold_cases()[0])
    judgments, analysis = asyncio.run(analyze_scenario(turns, targets, analyzer))
    c = analysis["C"]["turns"][targets.index(5)]
    assert c["code"] == "missing_or_unrelated_pair_evidence" and c["pairContradictory"] is None
    assert c["pairs"][1]["isContradictory"] is True and c["projectChecks"]["status"] == "complete"
    assert [turn.get("code") for turn in analysis["R"]["turns"]] == [None, None, "invalid_context_seq", "model_invalid_json", None]
    scores = score_judgments(targets, judgments, source_turns=turns)
    assert scores["status"] == "error" and scores["totalScore"] is None
    assert scores["metrics"]["C"]["evaluatedCount"] == 4 and scores["metrics"]["R"]["evaluatedCount"] == 3


def test_r_allows_a_grounded_transition_and_rejects_an_inconsistent_maximum(monkeypatch):
    def respond(proposal, data):
        reply = obvious_reply(proposal, data)
        if proposal == "RProposal" and data["target"]["seq"] in (4, 6):
            reply["responseMode"] = "topic_shift"
            status = "met" if data["target"]["seq"] == 4 else "unmet"
            reply["checklist"]["transitionConnection"] = {"status": status, "reason": "앞선 질문과의 연결 검사"}
        return reply

    analyzer, _ = mock_provider(monkeypatch, respond)
    turns, targets = case_turns(gold_cases()[2])
    judgments, analysis = asyncio.run(analyze_scenario(turns, targets, analyzer))
    assert next(row for row in judgments["R"] if row["seq"] == 4)["score"] == 4
    rejected = next(row for row in analysis["R"]["turns"] if row["seq"] == 6)
    assert rejected["code"] == "score_conflicts_with_checklist"
    scores = score_judgments(targets, judgments, source_turns=turns)
    assert scores["status"] == "partial" and scores["metrics"]["C"]["status"] == "complete"
    assert scores["metrics"]["R"]["score"] is None and scores["totalScore"] is None


@pytest.mark.parametrize("add_n", [False, True])
def test_cli_model_path_stores_versions_and_preserves_existing_results(tmp_path, monkeypatch, capsys, add_n):
    analyzer, calls = mock_provider(monkeypatch)
    monkeypatch.setattr(scenario_quality.ScenarioQualityAnalyzer, "from_env", lambda model: analyzer)
    raw, supplied = cited_sample()
    record_path, judgments_path = tmp_path / "record.json", tmp_path / "judgments.json"
    record_path.write_text(json.dumps(raw), encoding="utf-8")
    for row in supplied["C"]:
        row["isContradictory"] = False
    judgments_path.write_text(json.dumps(supplied), encoding="utf-8")
    args = ["quality", str(record_path), "--analyze", "--results-dir", str(tmp_path / "results")]
    if add_n:
        args.extend(["--judgments", str(judgments_path)])
    monkeypatch.setattr(sys, "argv", args)
    before = record_path.read_bytes()
    assert scenario_quality.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert len(calls) == 9 and result["metrics"]["C"]["contradictoryUtteranceCount"] == 1
    assert result["metrics"]["R"]["verifiedEvidence"][0]["reason"] == "흐름에 연결됨"
    assert result["status"] == ("complete" if add_n else "partial")
    assert result["metrics"]["N"]["status"] == ("complete" if add_n else "not_evaluated")
    assert (result["totalScore"] is not None) == add_n
    assert result["judgmentSource"] == ("model+file" if add_n else "model")
    assert result["model"] == "gemini/test-model" and result["promptVersion"]
    assert result["ruleVersion"] == scenario_quality.ANALYSIS_RULE_VERSION
    history = read_history(UUID(raw["trainingId"]), tmp_path / "results", record_path)
    assert history["runs"][0]["sourceComparison"] == "unchanged"
    assert history["runs"][0]["promptVersion"] == result["promptVersion"]
    assert record_path.read_bytes() == before


def test_diagnostic_status_for_missing_key(tmp_path):
    raw, supplied = cited_sample()
    path = tmp_path / "judgments.json"
    path.write_text(json.dumps(supplied), encoding="utf-8")
    analyzer = ScenarioQualityAnalyzer(Settings(), "test-model")
    result = scenario_quality.evaluate_selected(scenario_quality.select_record(raw), path, analyzer=analyzer)
    assert result["status"] == "partial" and result["totalScore"] is None
    assert result["metrics"]["N"]["status"] == "complete"
    assert all(result["metrics"][metric]["code"] == "model_not_configured" for metric in ("C", "R"))


def test_benchmark_reports_coverage_rank_ties_and_repeatability(monkeypatch):
    cases = gold_cases()
    analyzer, _ = mock_provider(monkeypatch)
    report = asyncio.run(benchmark(cases, analyzer, 2))
    for run in report["runs"]:
        assert run["targetTurns"] == 20 and run["C"]["coverage"] == run["R"]["coverage"] == 1
        assert run["R"]["mae"] == pytest.approx(10 / 20) and run["R"]["spearman"] is None
        assert run["outputValidation"]["jsonValidationPassRate"] == 1
    assert all(scores == {"C": 0, "R": 0} for scores in report["caseScoreStdDev"].values())

    exact = _summarize([{"id": "example", "labels": cases[2]["labels"], "scores": {},
                         "judgments": {"C": [], "R": [{"seq": label["seq"], "score": label["rScore"]}
                                                       for label in cases[2]["labels"]]},
                         "analysis": {"C": {"turns": []}, "R": {"turns": []}}}])
    assert exact["R"]["spearman"] == pytest.approx(1)
    assert exact["C"]["coverage"] == 0 and exact["outputValidation"]["jsonValidationPassRate"] is None
