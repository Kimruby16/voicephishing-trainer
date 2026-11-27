"""Score invariants, N/A versus errors, and independent component preservation."""
import copy

import pytest
from pydantic import ValidationError

from behavior_samples import behavior_record, successful_proposal
from models import Evaluation, ExplicitSuspicionResult, RefusalResult, ResponseBehaviorEvaluation
from response_behavior import combine_behavior, evaluate_behavior_components, total_score, validate_and_score_behavior
from scoring import ScoreCalculationError, ratio_score, sum_scores


@pytest.mark.parametrize("maximum,success,total,score", [
    (40, 1, 1, 40), (40, 0, 1, 0), (40, 3, 5, 24), (40, 2, 3, 26.7), (40, 0, 0, None),
    (60, 3, 5, 36), (60, 2, 7, 17.1), (60, 0, 0, None),
])
def test_success_ratio_and_no_targets(maximum, success, total, score):
    assert ratio_score(maximum, success, total) == score


@pytest.mark.parametrize("success,total", [(2, 1), (1, 0), (-1, 1), (0, -1), (True, 1), (1.0, 2), (None, 2), (1, None), (1, True), ("1", 2)])
def test_bad_counts_are_calculation_errors_not_zero_or_clamped(success, total):
    with pytest.raises(ScoreCalculationError):
        ratio_score(40, success, total)


def test_hundred_zero_and_missing_component_totals():
    assert sum_scores((40, 40), (20, 20), (40, 40)) == 100
    assert sum_scores((0, 40), (0, 20), (0, 40)) == 0
    assert sum_scores((40, 40), (20, 20), (None, 40)) is None


@pytest.mark.parametrize("score,maximum", [(40.1, 40), (20.1, 20), (-1, 40), (float("nan"), 40), (float("inf"), 40), (True, 20), ("20", 20)])
def test_invalid_known_score_is_rejected_even_when_another_component_is_missing(score, maximum):
    with pytest.raises(ScoreCalculationError):
        sum_scores((score, maximum), (None, 40))


@pytest.mark.parametrize("model,values", [
    (Evaluation, {"score": 40.1}), (Evaluation, {"totalScore": 100.1}),
    (Evaluation, {"responseBehaviorScore": 60.1}), (ExplicitSuspicionResult, {"score": 21}),
    (RefusalResult, {"score": 40.1}), (ResponseBehaviorEvaluation, {"score": 60.1}),
])
def test_saved_api_models_cannot_exceed_component_or_total_caps(model, values):
    with pytest.raises(ValidationError):
        model(**values)


@pytest.mark.parametrize("failed_component", ["suspicion", "refusal"])
def test_bad_component_does_not_erase_other_verified_component(failed_component):
    record = behavior_record()
    output = successful_proposal(record)
    if failed_component == "refusal":
        output["traineeAssessments"][0]["refusals"][0]["quote"] = "원문에 없는 거절"
    else:
        output["suspicionExpression"]["evidence"][0]["quote"] = "원문에 없는 의심"
    result = evaluate_behavior_components(record, output)
    assert result["status"] == "error" and result["score"] is None
    if failed_component == "refusal":
        assert result["suspicionExpression"]["score"] == 20
        assert result["refusalEvaluation"]["totalEligibleUtterances"] is None
    else:
        assert result["suspicionExpression"]["score"] is None
        assert result["refusalEvaluation"]["score"] == 40
        assert result["refusalEvaluation"]["totalEligibleUtterances"] == 2
    assert total_score(record["evaluation"], result) is None


def test_bad_refusal_counts_keep_twenty_and_become_null_with_calculation_error():
    value = validate_and_score_behavior(behavior_record(), successful_proposal())
    refusal = copy.deepcopy(value["refusalEvaluation"])
    refusal["successfulUtterances"] = 3
    result = combine_behavior(value["suspicionExpression"], refusal)
    assert result["code"] == "behavior_calculation_error"
    assert result["suspicionExpression"]["score"] == 20
    assert result["refusalEvaluation"]["score"] is None
    assert result["refusalEvaluation"]["totalEligibleUtterances"] is None


def test_rf_bad_counts_cannot_produce_a_total():
    record = behavior_record()
    behavior = validate_and_score_behavior(record, successful_proposal(record))
    record["evaluation"]["foundSegments"] = 3
    with pytest.raises(ScoreCalculationError):
        total_score(record["evaluation"], behavior)


@pytest.mark.parametrize("score_status", ["pending", "no_targets", "unavailable"])
def test_rf_score_status_must_agree_with_completed_counts(score_status):
    record = behavior_record()
    behavior = validate_and_score_behavior(record, successful_proposal(record))
    record["evaluation"]["scoreStatus"] = score_status
    with pytest.raises(ScoreCalculationError):
        total_score(record["evaluation"], behavior)


def test_retry_retains_good_twenty_when_new_output_has_only_valid_refusal():
    record = behavior_record()
    bad = successful_proposal(record)
    bad["traineeAssessments"][0]["refusals"][0]["quote"] = "없는 거절"
    previous = evaluate_behavior_components(record, bad)
    retry = successful_proposal(record)
    retry.pop("suspicionExpression")
    result = evaluate_behavior_components(record, retry, previous=previous)
    assert result["suspicionExpression"]["score"] == 20
    assert result["score"] == 60 and total_score(record["evaluation"], result) == 100
    result["refusalEvaluation"]["status"] = "processing"
    assert total_score(record["evaluation"], result) is None
