import json
import sys
from uuid import UUID, uuid4

import pytest

from scenario_quality import save_result, select_record
from scenario_quality_history import main, read_history
from scenario_quality_scoring import score_judgments
from test_scenario_quality_scoring import cited_sample


def test_cli_filters_sorts_and_compares_each_run(tmp_path, monkeypatch, capsys):
    raw, data = cited_sample()
    training_id = raw["trainingId"]
    results = tmp_path / "results"
    record_path = tmp_path / training_id / "record.json"
    record_path.parent.mkdir()

    def save():
        record = select_record(raw)
        result = score_judgments([1, 3, 5], data, source_turns=record.turns)
        return save_result(results, record, result, "2026-01-01T00:00:00+00:00")

    def query():
        assert main() == 0
        return json.loads(capsys.readouterr().out)

    monkeypatch.setenv("TRAINING_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["scenario_quality_history", training_id, "--results-dir", str(results)])
    assert query()["runs"] == []
    assert not results.exists()
    old = save()
    raw["turns"][1]["text"] += " 감사합니다."
    del data["C"][0]["evidence"]
    new = save()
    raw["evaluation"]["completedAt"] = "2026-11-19T12:30:00+00:00"
    record_path.write_text(json.dumps(raw), encoding="utf-8")
    raw["trainingId"] = str(uuid4())
    save()
    (results / "broken.json").write_text("{", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in results.iterdir()}
    output = query()
    assert output["currentSourceStatus"] == "available"
    assert output["skippedResultFiles"] == 1
    latest, first = output["runs"]
    assert latest["evaluationId"] == new["evaluationId"] and latest["sourceComparison"] == "unchanged"
    assert latest["scores"] == {"C": None, "R": pytest.approx(100 / 6), "N": pytest.approx(200 / 3)}
    assert latest["status"] == "partial" and latest["totalScore"] is None
    assert first["evaluationId"] == old["evaluationId"] and first["sourceComparison"] == "changed"
    assert first["totalScore"] == 50
    assert {p.name: p.read_bytes() for p in results.iterdir()} == before


@pytest.mark.parametrize("reason", ["record_missing", "unreadable_record", "training_id_mismatch", "rf_processing"])
def test_unavailable_source_keeps_scores_visible(tmp_path, reason):
    raw, data = cited_sample()
    record = select_record(raw)
    save_result(tmp_path / "results", record, score_judgments([1, 3, 5], data, source_turns=record.turns),
                "2026-01-01T00:00:00+00:00")
    path = tmp_path / "record.json"
    if reason == "unreadable_record":
        path.write_text("{", encoding="utf-8")
    elif reason != "record_missing":
        if reason == "training_id_mismatch":
            raw["trainingId"] = str(uuid4())
        else:
            raw["evaluation"]["status"] = "processing"
        path.write_text(json.dumps(raw), encoding="utf-8")
    result = read_history(UUID(str(record.trainingId)), tmp_path / "results", path)
    assert result["currentSourceStatus"] == reason
    assert result["runs"][0]["sourceComparison"] == "unknown"
    assert result["runs"][0]["totalScore"] == 50
