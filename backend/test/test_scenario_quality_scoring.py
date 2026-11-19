"""Offline arithmetic and coverage checks for per-caller scenario judgments."""
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from scenario_quality_scoring import score_judgments
from test_evaluation import sample


def judgments(seqs, contradictions, relevance, naturalness):
    return {
        "C": [{"seq": seq, "isContradictory": value} for seq, value in zip(seqs, contradictions, strict=True)],
        "R": [{"seq": seq, "score": value} for seq, value in zip(seqs, relevance, strict=True)],
        "N": [{"seq": seq, "score": value} for seq, value in zip(seqs, naturalness, strict=True)],
    }


def test_design_example():
    seqs = [1, 3, 4, 8]
    data = judgments(seqs, [False, True, False, False], [1, 4, 3, 4], [4] * 4)
    data["R"].reverse()
    result = score_judgments(seqs, data)
    assert result["status"] == "complete"
    assert result["callerUtteranceCount"] == 4
    c, r, n = (result["metrics"][key] for key in ("C", "R", "N"))
    assert (c["contradictoryUtteranceCount"], c["score"]) == (1, 75)
    assert (r["pointSum"], r["maxPointSum"], r["score"]) == (12, 16, 75)
    assert n["score"] == 100
    assert result["totalScore"] == float(Fraction(250, 3))


@pytest.mark.parametrize(("contradiction", "points", "expected"), [(False, 4, 100), (True, 0, 0)])
def test_extremes(contradiction, points, expected):
    result = score_judgments([1], judgments([1], [contradiction], [points], [points]))
    assert result["status"] == "complete"
    assert result["totalScore"] == expected


@pytest.mark.parametrize("value", [-1, 5, 2.5, 3.0, True, "3", None, float("nan")])
def test_invalid_points_only_invalidate_one_metric(value):
    data = judgments([1], [False], [value], [4])
    result = score_judgments([1], data)
    assert result["metrics"]["R"]["code"] == "invalid_points"
    assert result["metrics"]["R"]["pointSum"] is result["metrics"]["R"]["score"] is None
    assert result["metrics"]["C"]["score"] == result["metrics"]["N"]["score"] == 100
    assert result["status"] == "partial" and result["totalScore"] is None


@pytest.mark.parametrize(("rows", "code"), [
    ([], "missing_seq"),
    ([{"seq": 2, "isContradictory": False}], "unexpected_seq"),
    ([{"seq": True, "isContradictory": False}], "unexpected_seq"),
    ([{"seq": 1, "isContradictory": False}] * 2, "duplicate_seq"),
    ([{"seq": 1, "isContradictory": 0}], "invalid_contradiction"),
])
def test_contradiction_requires_one_boolean_per_caller_turn(rows, code):
    data = judgments([1], [False], [3], [4])
    data["C"] = rows
    result = score_judgments([1], data)
    assert result["metrics"]["C"]["code"] == code
    assert result["metrics"]["C"]["contradictoryUtteranceCount"] is None
    assert result["metrics"]["R"]["score"] == 75
    assert result["metrics"]["N"]["score"] == 100
    assert result["totalScore"] is None


def test_missing_all_judgments_and_no_targets_are_distinct():
    for targets, status in [([1], "error"), ([], "no_targets")]:
        result = score_judgments(targets, None)
        assert result["status"] == status and result["totalScore"] is None
        assert all(metric["score"] is None for metric in result["metrics"].values())


def cited_sample():
    record = sample()
    record["evaluation"]["status"] = "complete"
    for turn, text in zip(record["turns"], ["오후 두 시입니다.", "장소는 어디인가요?", "회의실입니다.",
                                            "시간을 다시 확인할게요.", "오후 세 시입니다."], strict=True):
        turn["text"] = text
    data = judgments([1, 3, 5], [False, False, True], [1, 1, 0], [4, 4, 0])
    def cite(seq, quote):
        return {"seq": seq, "speaker": record["turns"][seq - 1]["speaker"], "quote": quote}

    for rows in data.values():
        for row in rows:
            seq = row["seq"]
            row["evidence"] = [cite(seq, record["turns"][seq - 1]["text"])]
    data["C"][2]["evidence"].append(cite(1, "두 시"))
    data["R"][1]["evidence"].append(cite(2, "장소는 어디"))
    return record, data


def test_unrounded_total_through_manual_entry_point(tmp_path):
    record, data = cited_sample()
    record_path = tmp_path / "record.json"
    judgments_path = tmp_path / "judgments.json"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    judgments_path.write_text(json.dumps(data), encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "scenario_quality.py"
    results_dir = tmp_path / "results"
    cmd = [sys.executable, script, record_path, "--results-dir", results_dir]
    subprocess.run(cmd, capture_output=True, check=True)
    assert not results_dir.exists()
    cmd.extend(["--judgments", judgments_path])
    source_bytes = record_path.read_bytes()
    run = subprocess.run(cmd,
                         capture_output=True, check=True)
    result = json.loads(run.stdout)
    result_path = Path(result["resultPath"])
    stored = json.loads(result_path.read_text(encoding="utf-8"))
    assert result_path == results_dir / (result["evaluationId"] + ".json")
    assert stored == {k: v for k, v in result.items() if k != "resultPath"}
    assert stored["source"]["trainingId"] == record["trainingId"]
    assert stored["source"]["rfRuleVersion"] == record["evaluation"]["ruleVersion"]
    assert stored["judgmentSource"] == "mock" and stored["model"] is None
    assert stored["metrics"]["C"]["verifiedEvidence"][2]["isContradictory"] is True
    assert result["callerTurnSeqs"] == [1, 3, 5]
    assert result["totalScore"] == 50
    assert result["metrics"]["C"]["verifiedEvidence"][2]["evidence"] == data["C"][2]["evidence"]
    assert result["metrics"]["R"]["verifiedEvidence"][1]["evidence"] == data["R"][1]["evidence"]
    rounded_metrics = [round(metric["score"], 1) for metric in result["metrics"].values()]
    assert sum(rounded_metrics) / 3 != result["totalScore"]

    del data["N"][0]["evidence"]
    judgments_path.write_text(json.dumps(data), encoding="utf-8")
    run = subprocess.run(cmd,
                         capture_output=True, check=False)
    assert run.returncode == 1
    partial = json.loads(run.stdout)
    assert partial["status"] == "partial" and partial["totalScore"] is None
    assert partial["metrics"]["N"]["errors"] == [{"seq": 1, "code": "missing_evidence"}]
    assert partial["metrics"]["C"] == result["metrics"]["C"]
    saved_partial = json.loads(Path(partial["resultPath"]).read_text(encoding="utf-8"))
    assert saved_partial["metrics"] == partial["metrics"]
    assert saved_partial["source"]["inputHash"] == stored["source"]["inputHash"]
    assert saved_partial["evaluationId"] != stored["evaluationId"]
    assert json.loads(result_path.read_text(encoding="utf-8")) == stored
    assert record_path.read_bytes() == source_bytes


def test_result_hash_tracks_source_changes_and_preserves_parallel_runs(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from scenario_quality import save_result, select_record

    raw, data = cited_sample()
    record = select_record(raw)
    result = score_judgments([1, 3, 5], data, source_turns=record.turns)
    def save(source):
        return save_result(tmp_path, source, result, "2026-01-01T00:00:00+00:00")

    with ThreadPoolExecutor(max_workers=3) as pool:
        saved = list(pool.map(save, [record] * 3))
    assert len({row["evaluationId"] for row in saved}) == 3
    assert len(list(tmp_path.glob("*.json"))) == 3
    initial_hash = saved[0]["source"]["inputHash"]
    assert all(row["source"]["inputHash"] == initial_hash for row in saved)
    raw["evaluation"]["completedAt"] = "2026-01-02T00:00:00+00:00"
    assert save(select_record(raw))["source"]["inputHash"] == initial_hash
    raw["turns"][0]["text"] += " 수정"
    assert save(select_record(raw))["source"]["inputHash"] != initial_hash


def test_save_failure_returns_error_without_touching_source(tmp_path, monkeypatch, capsys):
    import scenario_quality

    raw, data = cited_sample()
    record_path, judgments_path = tmp_path / "record.json", tmp_path / "judgments.json"
    record_path.write_text(json.dumps(raw), encoding="utf-8")
    judgments_path.write_text(json.dumps(data), encoding="utf-8")
    before = record_path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["scenario_quality", str(record_path), "--judgments", str(judgments_path),
                                      "--results-dir", str(record_path)])
    assert scenario_quality.main() == 1
    message = json.loads(capsys.readouterr().out)
    assert message["status"] == "save_failed" and message["evaluationStatus"] == "complete"
    assert "resultPath" not in message and record_path.read_bytes() == before


@pytest.mark.parametrize(("metric", "evidence", "code"), [
    ("C", [], "missing_evidence"),
    ("R", [{"seq": True, "speaker": "C1", "quote": "두 시"}], "invalid_citation"),
    ("N", [{"seq": 3, "quote": "회의실"}], "invalid_citation"),
    ("R", [{"seq": 99, "speaker": "trainee", "quote": "장소"}], "unknown_evidence_seq"),
    ("R", [{"seq": 2, "speaker": "C1", "quote": "장소"}], "evidence_speaker_mismatch"),
    ("R", [{"seq": 3, "speaker": "C1", "quote": "두 시"}], "evidence_quote_mismatch"),
    ("N", [{"seq": 3, "speaker": "C1", "quote": " "}], "evidence_quote_mismatch"),
    ("R", [{"seq": 4, "speaker": "trainee", "quote": "시간"}], "future_evidence"),
    ("C", [{"seq": 2, "speaker": "trainee", "quote": "장소"}], "unexpected_context"),
    ("N", [{"seq": 1, "speaker": "C1", "quote": "두 시"}], "unexpected_context"),
    ("R", [{"seq": 2, "speaker": "trainee", "quote": "장소"}], "missing_target_evidence"),
])
def test_invalid_citations_preserve_other_turns_and_metrics(metric, evidence, code):
    from scenario_quality import caller_turn_seqs, select_record

    raw, data = cited_sample()
    record = select_record(raw)
    data[metric][1]["evidence"] = evidence
    result = score_judgments(caller_turn_seqs(record), data, source_turns=record.turns)
    failed = result["metrics"][metric]
    assert result["status"] == "partial" and result["totalScore"] is None
    assert failed["errors"] == [{"seq": 3, "code": code}]
    assert failed["score"] is None and failed["evaluatedCount"] == 2
    assert [row["seq"] for row in failed["verifiedEvidence"]] == [1, 5]
    assert all(item["status"] == "complete" for key, item in result["metrics"].items() if key != metric)
