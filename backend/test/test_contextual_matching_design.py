"""Binary design regressions; no model calls or production schema changes."""
import json
from pathlib import Path

import pytest

from contextual_matching_design import match_design

FIXTURES = json.loads((Path(__file__).parent / "fixtures/rf_contextual_matching_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", FIXTURES["cases"], ids=lambda case: case["id"])
def test_binary_matching_against_gold(case):
    assert match_design(case) == case["expected"]


def test_only_two_rf_states_and_two_input_results():
    assert set(FIXTURES["states"]) == {"CONFIRMED", "NOT_PRESENT"}
    assert {case["expected"]["isCorrect"] for case in FIXTURES["cases"]} == {True, False}
    assert {frozenset(case["statesPresent"]) for case in FIXTURES["cases"] if "statesPresent" in case} == {
        frozenset(), frozenset({"CONFIRMED"}), frozenset({"NOT_PRESENT"}),
        frozenset({"CONFIRMED", "NOT_PRESENT"}),
    }


def test_132_gold_has_two_positive_and_two_negative_per_type():
    corpus = json.loads((Path(__file__).parent / "fixtures/rf_contextual_132_cases.json").read_text(encoding="utf-8"))
    assert len(corpus) == 132
    codes = {case["targetRf"] for case in corpus}
    assert len(codes) == 33
    rules = json.loads((Path(__file__).parent / "fixtures/rf_contextual_rules.json").read_text(encoding="utf-8"))["rules"]
    assert {rule["rfCode"] for rule in rules} == codes
    assert all(rule["required"] and rule["excluded"] for rule in rules)
    for code in codes:
        states = [case["expectedTargetState"] for case in corpus if case["targetRf"] == code]
        assert states.count("CONFIRMED") == states.count("NOT_PRESENT") == 2
    for case in corpus:
        assert case["apiExecuted"] is False
        assert len(case["expectedRfAssessments"]) == 33
        assert {row["state"] for row in case["expectedRfAssessments"]} <= {"CONFIRMED", "NOT_PRESENT"}
        for row in case["expectedAssessmentHistory"]:
            assert row["state"] in {"CONFIRMED", "NOT_PRESENT"}
        confirmed = {row["rfCode"] for row in case["expectedRfAssessments"] if row["state"] == "CONFIRMED"}
        assert confirmed == set(case["expectedConfirmedRfCodes"])
        assert {event["rfCode"] for event in case["expectedRedFlagEvents"]} <= confirmed


def test_active_json_contains_no_third_judgment_or_ambiguous_match_contract():
    data = json.loads((Path(__file__).parent / "fixtures/contextual_matching_contract.json").read_text(encoding="utf-8"))
    assert set(data["rfStates"]) == {"CONFIRMED", "NOT_PRESENT"}
    assert data["inputResultField"] == "isCorrect"
    for name, example in data["matchingExamples"].items():
        assert match_design(example["designTestInput"]) == example["expectedMatch"], name
    serialized = json.dumps(data)
    for obsolete in ("ambiguousMatch", "CUE", "UNCERTAIN", "earlyWarningEvents", "unassessableInputEvents"):
        assert obsolete not in serialized
