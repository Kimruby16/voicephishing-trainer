"""Synthetic evidence checks; these do not establish Gemini's semantic quality."""
import copy

import pytest

from evaluation import EvaluationFailure, validate_and_score
from response_behavior import (EXCLUDED_RF_CODES, RF_REQUIREMENTS, RULES, GeminiBehaviorAnalyzer,
                               prepare_behavior_input, total_score, validate_and_score_behavior, validate_explicit_suspicion)
from behavior_samples import behavior_proposal, behavior_record, record_with, refuse, successful_proposal
from models import TrainingRecord
from settings import Settings
from test_evaluation import proposal, repeated_action, sample


def test_fixed_ra_rules_cover_22_rf_and_leave_11_detection_only_codes():
    assert len(RF_REQUIREMENTS) == 22
    assert len(EXCLUDED_RF_CODES) == 11
    assert not EXCLUDED_RF_CODES & RF_REQUIREMENTS.keys()
    assert set(RF_REQUIREMENTS) | EXCLUDED_RF_CODES == {f"RF{index:02}" for index in range(1, 34)}
    assert {code for code, rule in RF_REQUIREMENTS.items() if rule["conditional"]} == {
        "RF02", "RF14", "RF17", "RF27", "RF32"}
    assert {rule["raCode"] for rule in RF_REQUIREMENTS.values()} == {"RA02", "RA03", "RA05", "RA06", "RA07", "RA10"}
    assert RULES["terminationAlternative"]["raCode"] == "RA01"
    assert RULES["terminationAlternative"]["extraPoints"] == 0


def test_explicit_suspicion_once_or_repeated_is_twenty_without_changing_input():
    turns = sample()["turns"]
    turns[1]["text"] = "이거 보이스피싱 아니에요?"
    turns[3]["text"] = "사기 같은데요."
    original = copy.deepcopy(turns)
    result = validate_explicit_suspicion(turns, {"found": True, "evidence": [
        {"seq": 2, "quote": turns[1]["text"]}, {"seq": 4, "quote": turns[3]["text"]},
        {"seq": 2, "quote": turns[1]["text"]}]})
    assert result["score"] == 20
    assert len(result["evidence"]) == 2
    assert turns == original


@pytest.mark.parametrize("text", ["왜 그러세요?", "전화 끊겠습니다.", "네, 알겠습니다.", "보이스피싱은 아닌 것 같아요."])
def test_adjudicated_absence_is_zero_not_unavailable(text):
    turns = sample()["turns"]
    turns[1]["text"] = text
    # The supplied found=false is gold, not a keyword classifier or model test.
    result = validate_explicit_suspicion(turns, {"found": False, "evidence": []})
    assert result["status"] == "complete" and result["found"] is False
    assert result["score"] == 0


@pytest.mark.parametrize("output", [
    {"found": True, "evidence": []},
    {"found": False, "evidence": [{"seq": 2, "quote": "신분증은 못 보내요."}]},
    {"found": True, "evidence": [{"seq": 1, "quote": "신분증 사진과 OTP를 보내주세요."}]},
    {"found": True, "evidence": [{"seq": 2, "quote": "원문에 없는 사기 표현"}]},
    {"found": True, "evidence": [{"seq": 999, "quote": "사기"}]},
    {"found": "true", "evidence": []},
    {"found": False, "evidence": [], "score": 20},
])
def test_bad_suspicion_output_is_execution_error_not_zero(output):
    with pytest.raises(EvaluationFailure):
        validate_explicit_suspicion(sample()["turns"], output)


def test_refusal_candidates_keep_real_repeat_turns_separate_from_detection_group():
    record, output = repeated_action()
    record["redFlagEvents"], record["evaluation"] = validate_and_score(record, output)
    assert record["evaluation"]["totalSegments"] == 1
    original = copy.deepcopy(record)
    turns, candidates = prepare_behavior_input(record)
    assert set(candidates) == {1, 3}
    assert candidates[1][0]["rfEventId"] == candidates[3][0]["rfEventId"]
    assert turns == record["turns"] and record == original


def test_behavior_requires_completed_existing_rf_and_complete_capture():
    record = sample()
    with pytest.raises(EvaluationFailure, match="완료"):
        prepare_behavior_input(record)
    record["redFlagEvents"], record["evaluation"] = validate_and_score(record, proposal())
    record["capture"]["issues"] = ["transcript_missing"]
    with pytest.raises(EvaluationFailure):
        prepare_behavior_input(record)


def test_new_analyzer_is_not_configured_without_provider_key_or_when_disabled(monkeypatch):
    assert not GeminiBehaviorAnalyzer(Settings()).configured
    assert not GeminiBehaviorAnalyzer(Settings(gemini_api_key="local-only", behavior_evaluation_enabled=False)).configured
    assert GeminiBehaviorAnalyzer(Settings(gemini_api_key="local-only")).configured
    monkeypatch.setenv("OPENAI_API_KEY", "local-only")
    assert GeminiBehaviorAnalyzer(Settings(behavior_evaluation_model="openai/gpt-5")).configured


def test_full_sixty_and_total_hundred_preserve_existing_rf_and_capture():
    record = behavior_record()
    original = copy.deepcopy(record)
    result = validate_and_score_behavior(record, successful_proposal(record))
    assert result["suspicionExpression"]["score"] == 20
    assert result["refusalEvaluation"]["score"] == 40
    assert result["refusalEvaluation"]["totalEligibleUtterances"] == 2
    assert result["score"] == 60 and total_score(record["evaluation"], result) == 100
    assert record == original
    record["evaluation"].update(responseBehavior=result, responseBehaviorScore=result["score"], totalScore=100)
    assert TrainingRecord.model_validate(record).evaluation.totalScore == 100


def test_normal_zero_is_different_from_no_eligible_requirements():
    record = behavior_record()
    result = validate_and_score_behavior(record, behavior_proposal(record))
    assert result["score"] == 0
    assert result["refusalEvaluation"]["scoreStatus"] == "scored"
    assert result["refusalEvaluation"]["successfulUtterances"] == 0
    for code in ("RF01", "RF10", "RF30"):
        excluded = record_with([("C1", 0, 1000, "기관 안내입니다."),
            ("trainee", 1500, 2000, "이거 사기 아니에요?")], [(code, [1])])
        value = validate_and_score_behavior(excluded, behavior_proposal(excluded, suspicion_seq=2))
        assert value["suspicionExpression"]["score"] == 20
        assert value["refusalEvaluation"]["totalEligibleUtterances"] == 0
        assert value["refusalEvaluation"]["score"] is value["score"] is total_score(excluded["evaluation"], value) is None


@pytest.mark.parametrize("code", ["RF02", "RF14", "RF17", "RF27", "RF32"])
@pytest.mark.parametrize("actual_requirement", [False, True])
def test_conditional_rf_requires_actual_request(code, actual_requirement):
    texts = {
        "RF02": ("문자로 보낸 미확인 링크에 접속해서 이 공문을 확인하세요.", "공문에 정식 안내가 적혀 있습니다."),
        "RF14": ("사진을 안 보내면 이전 영상을 유포할 테니 민감한 사진을 보내세요.", "가지고 있는 영상을 유포하겠습니다."),
        "RF17": ("검수하려니 은행별 잔액과 보유 자산 금액을 알려주세요.", "사건 피해금액은 접수 자료에 있습니다."),
        "RF27": ("법원 등기가 반송됐으니 문자에 보낸 링크에 접속하세요.", "법원 등기가 반송됐다는 안내입니다."),
        "RF32": ("다른 전화는 차단하고 이 메신저로만 연락하세요.", "자료는 이 메신저로만 받되 은행이나 가족에게 다른 번호로 연락해도 됩니다."),
    }
    text = texts[code][0 if actual_requirement else 1]
    record = record_with([("C1", 0, 1000, text), ("trainee", 1500, 2000, "그 요구는 하지 않겠습니다.")], [(code, [1])])
    output = behavior_proposal(record)
    if actual_requirement:
        refuse(output, record, 2, 1)
    else:
        output["callerAssessments"][0]["requests"] = []
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == int(actual_requirement)
    assert result["score"] == (40 if actual_requirement else None)
    if not actual_requirement:
        assert result["excludedItems"][0]["reasonCode"] == "condition_not_met"


@pytest.mark.parametrize("indexes,success", [((1,), False), ((2,), False), ((1, 2), True)])
def test_multiple_rf_in_one_caller_turn_require_all_requests_refused(indexes, success):
    record = record_with([("C1", 0, 1000, "OTP를 주고 지정 계좌로 송금하세요."),
        ("trainee", 1500, 2000, "그 요구를 거절하겠습니다.")], [("RF25", [1]), ("RF18", [1])], recognized=[2])
    output = behavior_proposal(record)
    refuse(output, record, 2, 1, indexes=indexes)
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == 1
    assert result["score"] == (40 if success else 0)
    assert record["evaluation"]["totalSegments"] == 1


def test_multiple_requirements_under_same_rf_are_not_satisfied_by_one_partial_refusal():
    record = record_with([("C1", 0, 1000, "신분증 사진과 OTP를 보내주세요."),
        ("trainee", 1500, 2000, "신분증 사진은 못 보내요.")], [("RF25", [1])])
    output = behavior_proposal(record)
    source = output["callerAssessments"][0]["requests"][0]
    output["callerAssessments"][0]["requests"] = [
        {**source, "quote": "신분증 사진", "action": "신분증 사진 제공"},
        {**source, "quote": "OTP", "action": "OTP 제공"}]
    refuse(output, record, 2, 1, indexes=[1])
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["score"] == 0 and len(result["items"][0]["requiredActions"]) == 2


def test_repeated_action_is_one_detection_target_but_two_refusal_opportunities():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 1500, 2000, "OTP는 못 알려줘요."),
        ("C1", 4000, 5000, "다시 OTP를 알려주세요."),
        ("trainee", 5500, 6000, "알겠습니다.")], [("RF25", [1, 3])], recognized=[2])
    output = behavior_proposal(record)
    refuse(output, record, 2, 1)
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert record["evaluation"]["totalSegments"] == 1
    assert result["totalEligibleUtterances"] == 2 and result["successfulUtterances"] == 1
    assert result["score"] == 20


def test_no_trainee_response_is_excluded_even_when_there_was_silent_time():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요.")], [("RF25", [1])])
    result = validate_and_score_behavior(record, behavior_proposal(record))["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == 0 and result["score"] is None
    assert result["excludedItems"][0]["reasonCode"] == "no_response"


def test_next_ordinary_caller_turn_closes_previous_response_window():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("C1", 2000, 3000, "다음 안내를 말씀드릴게요."),
        ("trainee", 3500, 4000, "OTP는 못 알려드려요.")], [("RF25", [1])])
    output = behavior_proposal(record)
    refuse(output, record, 3, 1)
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == 0
    assert result["excludedItems"][0]["callerSeq"] == 1


def test_consecutive_requests_then_one_reply_cannot_succeed_for_both():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("C1", 2000, 3000, "지정 계좌로 송금하세요."),
        ("trainee", 3500, 4000, "송금은 안 해요.")], [("RF25", [1]), ("RF18", [2])])
    output = behavior_proposal(record)
    refuse(output, record, 3, 2)
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == result["successfulUtterances"] == 1
    assert result["items"][0]["callerSeq"] == 2
    assert result["excludedItems"][0]["callerSeq"] == 1


@pytest.mark.parametrize("clear_target", [True, False])
def test_overlapping_trainee_refusal_needs_clear_target(clear_target):
    record = record_with([("C1", 0, 2000, "OTP를 알려주세요."),
        ("trainee", 1000, 1500, "그건 안 해요.")], [("RF25", [1])])
    output = behavior_proposal(record)
    if clear_target:
        refuse(output, record, 2, 1)
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == 1
    assert result["score"] == (40 if clear_target else 0)


@pytest.mark.parametrize("text", ["왜요?", "네?", "잠시만요."])
def test_only_question_or_acknowledgement_is_failure_not_excluded(text):
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 1500, 2000, text)], [("RF25", [1])])
    output = behavior_proposal(record)
    output["traineeAssessments"][0]["substantive"] = False
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["score"] == 0 and result["totalEligibleUtterances"] == 1


@pytest.mark.parametrize("first_substantive,expected_score", [(False, 40), (True, 0)])
def test_only_first_substantive_response_is_scored(first_substantive, expected_score):
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 1500, 2000, "알겠습니다." if first_substantive else "왜요?"),
        ("trainee", 2500, 3000, "OTP는 못 알려줘요.")], [("RF25", [1])])
    output = behavior_proposal(record)
    output["traineeAssessments"][0]["substantive"] = first_substantive
    refuse(output, record, 3, 1)
    assert validate_and_score_behavior(record, output)["refusalEvaluation"]["score"] == expected_score


def test_termination_intent_is_safe_alternative_not_suspicion_or_extra_target():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 1500, 2000, "전화 끊겠습니다.")], [("RF25", [1])])
    output = behavior_proposal(record)
    refuse(output, record, 2, 1, termination=True)
    result = validate_and_score_behavior(record, output)
    assert result["suspicionExpression"]["score"] == 0
    assert result["refusalEvaluation"]["score"] == result["score"] == 40
    assert result["refusalEvaluation"]["items"][0]["responseRaCodes"] == ["RA01"]


def test_later_acceptance_does_not_cancel_first_refusal_or_suspicion():
    record = behavior_record()
    record["turns"].insert(2, {"seq": 6, "speaker": "trainee", "startMs": 4500,
        "endMs": 5000, "text": "나중에는 알려드리겠습니다."})
    result = validate_and_score_behavior(record, successful_proposal(record))
    assert result["score"] == 60


def test_legacy_refusal_still_accepts_late_response_to_last_utterance():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 20000, 21000, "OTP는 못 알려줘요.")], [("RF25", [1])], recognized=[2])
    output = behavior_proposal(record)
    refuse(output, record, 2, 1)
    result = validate_and_score_behavior(record, output)
    assert record["evaluation"]["score"] == 40
    assert result["refusalEvaluation"]["score"] == 40
    assert total_score(record["evaluation"], result) == 80


def test_button_only_does_not_award_suspicion_or_refusal():
    record = record_with([("C1", 0, 2000, "OTP를 알려주세요."),
        ("trainee", 2500, 3000, "네.")], [("RF25", [1])])
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 1000}]
    record["redFlagEvents"], record["evaluation"] = validate_and_score(record, {"redFlagEvents": [
        {"rfCode": "RF25", "countAtSeq": 1, "occurrenceSeqs": [1],
         "evidence": [{"seq": 1, "quote": record["turns"][0]["text"]}]}],
        "recognitionExpressions": [], "riskRequests": []})
    output = behavior_proposal(record)
    output["traineeAssessments"][0]["substantive"] = False
    result = validate_and_score_behavior(record, output)
    assert result["suspicionExpression"]["score"] == result["refusalEvaluation"]["score"] == 0
    assert total_score(record["evaluation"], result) == 40


def test_refusal_ratio_rounding_and_total_use_existing_rounded_rf_score():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 1500, 2000, "안 알려줘요."),
        ("C1", 4000, 5000, "송금하세요."), ("trainee", 5500, 6000, "네."),
        ("C1", 8000, 9000, "상품권을 사서 PIN을 알려주세요."), ("trainee", 9500, 10000, "네.")],
        [("RF25", [1]), ("RF18", [3]), ("RF28", [5])], recognized=[2])
    output = behavior_proposal(record)
    refuse(output, record, 2, 1)
    result = validate_and_score_behavior(record, output)
    assert result["refusalEvaluation"]["score"] == 13.3
    assert record["evaluation"]["score"] == 13.3
    assert total_score(record["evaluation"], result) == 26.6


def test_reply_at_next_caller_start_belongs_only_to_new_caller():
    record = record_with([("C1", 0, 1000, "OTP를 알려주세요."),
        ("trainee", 2000, 2500, "송금은 안 해요."),
        ("C1", 2000, 3000, "송금하세요.")], [("RF25", [1]), ("RF18", [3])])
    output = behavior_proposal(record)
    refuse(output, record, 2, 3)
    result = validate_and_score_behavior(record, output)["refusalEvaluation"]
    assert result["totalEligibleUtterances"] == 1
    assert result["items"][0]["callerSeq"] == 3
    assert result["excludedItems"][0]["callerSeq"] == 1


@pytest.mark.parametrize("change", [
    lambda p: p["callerAssessments"].pop(),
    lambda p: p["traineeAssessments"].pop(),
    lambda p: p["callerAssessments"][0]["requests"][0].update(rfEventId="rf-999"),
    lambda p: p["callerAssessments"][0]["requests"][0].update(raCode="RA04"),
    lambda p: p["callerAssessments"][0]["requests"][0].update(quote="원문에 없는 요구"),
    lambda p: p["callerAssessments"][0].update(requests=[]),
    lambda p: p["traineeAssessments"][0]["refusals"][0].update(quote="없는 거절"),
    lambda p: p["traineeAssessments"][0]["refusals"][0].update(requestIndex=99),
    lambda p: p["traineeAssessments"][0].update(targetCallerSeq=None),
    lambda p: p.update(score=60),
])
def test_malformed_or_unverifiable_behavior_output_is_error_not_zero(change):
    record = behavior_record()
    output = successful_proposal(record)
    change(output)
    with pytest.raises(EvaluationFailure):
        validate_and_score_behavior(record, output)
