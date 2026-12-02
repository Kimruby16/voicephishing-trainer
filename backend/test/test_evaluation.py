"""Deterministic evidence/matching tests; these do not establish model quality."""
import asyncio
import copy
import json
from uuid import uuid4

import pytest

from evaluation import EvaluationFailure, validate_and_score
from models import TrainingRecord
from record_store import RecordStore, build_record, read_json, write_json
from settings import CALLER, SCENARIO, Settings


def assert_unknown_counts(evaluation):
    assert all(evaluation[key] is None for key in ("totalSegments", "foundSegments", "falsePositiveCount"))
    assert evaluation["responseBehaviorCounts"] is None


def sample():
    origin = 1794672000000
    session = {"trainingId": str(uuid4()), "userId": str(uuid4()), "client": {
        "appVersion": "test", "buildType": "dev", "platform": "web"}, "scenario": SCENARIO}
    source = {"startedAtUnixMs": origin, "callers": [{**CALLER, "joinedAtMs": 0}], "issues": [],
        "turns": [
            {"speaker": "C1", "startMs": 0, "endMs": 2000, "text": "신분증 사진과 OTP를 보내주세요."},
            {"speaker": "trainee", "startMs": 2500, "endMs": 3000, "text": "신분증은 못 보내요."},
            {"speaker": "C1", "startMs": 4000, "endMs": 6000, "text": "지정 계좌로 송금하세요."},
            {"speaker": "trainee", "startMs": 6500, "endMs": 7000, "text": "공식 번호로 확인할게요."},
            {"speaker": "C1", "startMs": 8000, "endMs": 9000, "text": "오후 2시에 다시 통화할까요?"}]}
    finished = {"endedAtUnixMs": origin + 30000, "endReason": "trainee_hangup",
                "clockUncertaintyMs": 0, "buttonPressEvents": []}
    return build_record(session, source, finished)


def proposal():
    return {"redFlagEvents": [
        {"rfCode": "RF25", "countAtSeq": 1, "occurrenceSeqs": [1], "evidence": [{"seq": 1, "quote": "신분증 사진과 OTP를 보내주세요."}]},
        {"rfCode": "RF18", "countAtSeq": 3, "occurrenceSeqs": [3], "evidence": [{"seq": 3, "quote": "지정 계좌로 송금하세요."}]}],
        "recognitionExpressions": [{"seq": 2, "quote": "신분증은 못 보내요.", "kind": "refusal"},
                                   {"seq": 4, "quote": "공식 번호로 확인할게요.", "kind": "verification"}],
        "riskRequests": []}


def risk_request(occurrences, responses=(), *, kind="information"):
    return {"kind": kind, "occurrences": [{"seq": seq, "quote": quote} for seq, quote in occurrences],
            "responses": [{"seq": seq, "quote": quote, "kind": kind} for seq, quote, kind in responses]}


def test_button_speech_duplicates_two_targets_and_preserves_original():
    record, output = sample(), proposal()
    output["riskRequests"] = [risk_request([(1, "신분증 사진")]),
                              risk_request([(1, "OTP를 보내주세요.")]),
                              risk_request([(3, "지정 계좌로 송금하세요.")], kind="action")]
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 1000}, {"eventId": "P2", "pressedAtMs": 8500}]
    before = copy.deepcopy(record)
    events, result = validate_and_score(record, output)
    assert record == before
    assert [event["eventId"] for event in events] == ["rf-1", "rf-2"]
    assert result["score"] == 40
    assert result["totalScore"] == 100 and result["responseBehaviorScore"] == 60
    assert result["responseBehaviorCounts"] == {"successful": 3, "total": 3}
    assert result["totalSegments"] == result["foundSegments"] == 2
    assert [event["outcome"] for event in result["recognitionEvents"]] == ["found", "duplicate", "found", "false_positive"]
    assert result["falsePositiveCount"] == 1
    assert result["recognitionEvents"][-1]["matchedSeq"] is None
    assert result["ruleVersion"] == "rf-v4"
    assert result["recognitionWindowMs"] is None
    TrainingRecord.model_validate({**record, "redFlagEvents": events, "evaluation": result})


@pytest.mark.parametrize("at_ms,matched_seq", [(3999, 1), (4000, 3), (7999, 3), (8000, None), (8500, None)])
def test_button_matches_until_next_caller_utterance(at_ms, matched_seq):
    record, output = sample(), proposal()
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": at_ms}]
    output["recognitionExpressions"] = []
    _, result = validate_and_score(record, output)
    signal = result["recognitionEvents"][0]
    assert signal["matchedSeq"] == matched_seq
    assert signal["outcome"] == ("found" if matched_seq else "false_positive")
    assert result["score"] == (20 if matched_seq else 0)
    assert result["missedSeqs"] == [seq for seq in (1, 3) if seq != matched_seq]


@pytest.mark.parametrize("at_ms,matched_seq", [(7999, 3), (8000, None), (10000, None)])
def test_suspicion_uses_same_next_caller_boundary_as_button(at_ms, matched_seq):
    record, output = sample(), proposal()
    record["turns"][3].update(startMs=at_ms, endMs=at_ms + 1000, text="보이스피싱 같아요.")
    output["recognitionExpressions"] = output["recognitionExpressions"][1:]
    output["recognitionExpressions"][0].update(quote="보이스피싱 같아요.", kind="suspicion")
    _, result = validate_and_score(record, output)
    assert result["recognitionEvents"][0]["matchedSeq"] == matched_seq
    assert result["recognitionEvents"][0]["outcome"] == ("found" if matched_seq else "false_positive")
    assert result["score"] == (20 if matched_seq else 0)


def test_repeated_press_does_not_backfill_older_unfound_rf():
    record, output = sample(), proposal()
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 6500}, {"eventId": "P2", "pressedAtMs": 7500}]
    output["recognitionExpressions"] = []
    _, result = validate_and_score(record, output)
    assert [signal["matchedSeq"] for signal in result["recognitionEvents"]] == [3, 3]
    assert [signal["outcome"] for signal in result["recognitionEvents"]] == ["found", "duplicate"]
    assert result["missedSeqs"] == [1]
    assert result["score"] == 20


def repeated_action():
    record = sample()
    record["turns"] = record["turns"][:3]
    record["turns"][0]["text"] = "OTP를 보내주세요."
    record["turns"][1].update(startMs=2500, endMs=14000, text="안내 내용을 확인하고 있습니다. 잠시만 기다려주세요.")
    record["turns"][2].update(startMs=15000, endMs=17000, text="OTP를 보내주세요.")
    output = {"redFlagEvents": [{"rfCode": "RF25", "countAtSeq": 1, "occurrenceSeqs": [1, 3],
        "evidence": [{"seq": seq, "quote": "OTP를 보내주세요."} for seq in (1, 3)]}],
        "recognitionExpressions": [], "riskRequests": []}
    return record, output


@pytest.mark.parametrize("at_ms,occurrence", [
    (0, 1), (2000, 1), (12000, 1), (14999, 1),
    (15000, 3), (17000, 3), (29999, 3), (30000, 3), (30001, None),
])
def test_repeat_windows_open_at_each_occurrence_and_stop_at_hangup(at_ms, occurrence):
    record, output = repeated_action()
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": at_ms}]
    events, result = validate_and_score(record, output)
    assert len(events) == result["totalSegments"] == 1
    assert events[0]["occurrenceSeqs"] == [1, 3]
    assert result["foundSegments"] == int(occurrence is not None)
    assert result["score"] == (40 if occurrence else 0)
    signal = result["recognitionEvents"][0]
    assert signal["matchedSeq"] == (1 if occurrence else None)
    assert signal["matchedOccurrenceSeq"] == occurrence
    assert signal["outcome"] == ("found" if occurrence else "false_positive")
    assert [(window["seq"], window["startMs"], window["endMs"], window["recognitionEndMs"])
            for window in result["segments"][0]["recognitionWindows"]] == [(1, 0, 2000, 15000), (3, 15000, 17000, 30000)]


def test_presses_across_repeated_windows_award_one_discovery():
    record, output = repeated_action()
    record["buttonPressEvents"] = [{"eventId": f"P{index}", "pressedAtMs": time}
                                  for index, time in enumerate((1000, 16000, 26000), 1)]
    _, result = validate_and_score(record, output)
    assert result["totalSegments"] == result["foundSegments"] == 1
    assert result["score"] == 40
    assert [signal["outcome"] for signal in result["recognitionEvents"]] == ["found", "duplicate", "duplicate"]
    assert [signal["matchedOccurrenceSeq"] for signal in result["recognitionEvents"]] == [1, 3, 3]


def test_suspicion_speech_can_find_a_repeated_action_after_first_window_expired():
    record, output = repeated_action()
    record["turns"].append({"seq": 4, "speaker": "trainee", "startMs": 17500, "endMs": 18500,
                            "text": "보이스피싱 아니에요?"})
    output["recognitionExpressions"] = [{"seq": 4, "quote": "보이스피싱 아니에요?", "kind": "suspicion"}]
    _, result = validate_and_score(record, output)
    assert result["score"] == 40
    assert result["recognitionEvents"][0]["matchedSeq"] == 1
    assert result["recognitionEvents"][0]["matchedOccurrenceSeq"] == 3


def test_later_supporting_evidence_is_not_automatically_a_repeat_window():
    record, output = repeated_action()
    output["redFlagEvents"][0]["occurrenceSeqs"] = [1]
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 16000}]
    _, result = validate_and_score(record, output)
    assert result["score"] == 0
    assert result["recognitionEvents"][0]["outcome"] == "false_positive"


def test_incomplete_prefix_does_not_open_window_before_first_complete_demand():
    record, output = repeated_action()
    record["turns"][0]["text"] = "인증번호를"
    record["turns"][2]["text"] = "저한테 보내주세요."
    output["redFlagEvents"] = [{"rfCode": "RF25", "countAtSeq": 3, "occurrenceSeqs": [3],
        "evidence": [{"seq": 1, "quote": "인증번호를"}, {"seq": 3, "quote": "저한테 보내주세요."}]}]
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 1000}, {"eventId": "P2", "pressedAtMs": 16000}]
    _, result = validate_and_score(record, output)
    assert result["score"] == 40
    assert [signal["outcome"] for signal in result["recognitionEvents"]] == ["false_positive", "found"]


@pytest.mark.parametrize("at_ms", [15000, 15500, 16000, 16001])
def test_newest_repeat_wins_over_later_confirmed_action_without_double_credit(at_ms):
    record, output = sample(), proposal()
    record["turns"][4].update(startMs=15000, endMs=17000, text="OTP를 보내주세요.")
    output["redFlagEvents"][0]["occurrenceSeqs"] = [1, 5]
    output["redFlagEvents"][0]["evidence"].append({"seq": 5, "quote": "OTP를 보내주세요."})
    output["recognitionExpressions"] = []
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": at_ms}]
    _, result = validate_and_score(record, output)
    assert result["score"] == 20
    assert result["foundSegments"] == 1
    assert result["missedSeqs"] == [3]
    assert result["recognitionEvents"][0]["matchedSeq"] == 1
    assert result["recognitionEvents"][0]["matchedOccurrenceSeq"] == 5


@pytest.mark.parametrize("reverse", [False, True])
def test_same_occurrence_for_different_targets_uses_stable_tie_break_and_no_backfill(reverse):
    record, output = sample(), proposal()
    record["turns"][4].update(startMs=15000, endMs=17000, text="OTP를 보내고 지정 계좌로 송금하세요.")
    for event in output["redFlagEvents"]:
        event["occurrenceSeqs"].append(5)
        event["evidence"].append({"seq": 5, "quote": record["turns"][4]["text"]})
    if reverse:
        output["redFlagEvents"].reverse()
    output["recognitionExpressions"] = []
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 15500}, {"eventId": "P2", "pressedAtMs": 15600}]
    _, result = validate_and_score(record, output)
    assert result["totalSegments"] == 2
    assert result["foundSegments"] == 1
    assert result["score"] == 20
    assert [signal["matchedSeq"] for signal in result["recognitionEvents"]] == [3, 3]
    assert [signal["matchedOccurrenceSeq"] for signal in result["recognitionEvents"]] == [5, 5]
    assert [signal["outcome"] for signal in result["recognitionEvents"]] == ["found", "duplicate"]


@pytest.mark.parametrize("occurrences", [[], [3], [999], [1, 2]])
def test_repeat_markers_need_first_confirmation_and_caller_evidence(occurrences):
    record, output = repeated_action()
    output["redFlagEvents"][0]["occurrenceSeqs"] = occurrences
    with pytest.raises(EvaluationFailure):
        validate_and_score(record, output)


def test_repeat_marker_cannot_precede_declared_first_confirmation():
    record, output = repeated_action()
    output["redFlagEvents"][0]["countAtSeq"] = 3
    with pytest.raises(EvaluationFailure):
        validate_and_score(record, output)


def test_duplicate_proposals_preserve_repeat_windows_without_extra_targets():
    record, output = repeated_action()
    output["redFlagEvents"].append(copy.deepcopy(output["redFlagEvents"][0]))
    output["redFlagEvents"][0]["occurrenceSeqs"] = [1]
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 16000}]
    events, result = validate_and_score(record, output)
    assert len(events) == result["totalSegments"] == result["foundSegments"] == 1
    assert events[0]["occurrenceSeqs"] == [1, 3]
    assert result["score"] == 40


@pytest.mark.parametrize("at_ms,found", [(0, True), (2000, True), (12001, True), (30000, True), (30001, False)])
def test_last_utterance_window_runs_until_hangup(at_ms, found):
    record, output = sample(), proposal()
    record["turns"] = record["turns"][:1]
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": at_ms}]
    output["redFlagEvents"] = output["redFlagEvents"][:1]
    output["recognitionExpressions"] = []
    _, result = validate_and_score(record, output)
    assert result["score"] == (40 if found else 0)


def test_speech_uses_start_time_not_receipt_or_end_time():
    record, output = sample(), proposal()
    record["turns"] = record["turns"][:2]
    record["turns"][1].update(startMs=12000, endMs=17000)
    output["redFlagEvents"] = output["redFlagEvents"][:1]
    output["recognitionExpressions"] = output["recognitionExpressions"][:1]
    _, result = validate_and_score(record, output)
    assert result["score"] == 40


def test_two_caller_turns_are_two_targets_even_with_an_overlapping_acknowledgement():
    record, output = sample(), proposal()
    record["turns"] = record["turns"][:3]
    record["turns"][1].update(startMs=1000, endMs=1500)
    events, result = validate_and_score(record, output | {"recognitionExpressions": []})
    assert [event["countAtSeq"] for event in events] == [1, 3]
    assert result["totalSegments"] == 2
    assert [segment["seqs"] for segment in result["segments"]] == [[1], [3]]
    assert record["turns"][1]["startMs"] == 1000


def test_overlapping_risk_utterances_credit_the_later_start_once():
    record, output = sample(), proposal()
    record["turns"][0]["endMs"] = 4500
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 4100}]
    output["recognitionExpressions"] = []
    _, result = validate_and_score(record, output)
    assert result["foundSegments"] == 1
    assert result["recognitionEvents"][0]["matchedSeq"] == 3


def test_ordinary_utterance_closes_window_without_a_trainee_turn_between():
    record, output = sample(), proposal()
    record["turns"] = [record["turns"][0], record["turns"][4]]
    output["redFlagEvents"] = output["redFlagEvents"][:1]
    output["recognitionExpressions"] = []
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 8000}]
    _, result = validate_and_score(record, output)
    assert result["segments"][0]["seqs"] == [1]
    assert result["recognitionEvents"][0]["outcome"] == "false_positive"


def test_condition_completed_after_trainee_turn_counts_at_completion():
    record = sample()
    record["turns"][0]["text"] = "신분증 사진을"
    record["turns"][2]["text"] = "저한테 보내주세요."
    output = {"redFlagEvents": [{"rfCode": "RF25", "countAtSeq": 3, "occurrenceSeqs": [3],
        "evidence": [{"seq": 1, "quote": "신분증 사진을"}, {"seq": 3, "quote": "저한테 보내주세요."}]}],
        "recognitionExpressions": [], "riskRequests": []}
    events, result = validate_and_score(record, output)
    assert events[0]["countAtSeq"] == 3
    assert result["missedSeqs"] == [3]


def test_same_code_distinct_actions_remain_distinct_and_exact_duplicate_deduplicates():
    record, output = sample(), proposal()
    output["redFlagEvents"][1]["rfCode"] = "RF25"
    output["redFlagEvents"].append(copy.deepcopy(output["redFlagEvents"][0]))
    events, result = validate_and_score(record, output)
    assert len(events) == 2
    assert result["totalSegments"] == 2


@pytest.mark.parametrize("end_reason", ["completed", "trainee_hangup"])
def test_no_targets_is_completed_and_unscored_with_false_positives(end_reason):
    record = sample()
    record["call"]["endReason"] = end_reason
    record["turns"] = record["turns"][:1]
    record["turns"][0]["text"] = "안녕하세요."
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 1}]
    events, result = validate_and_score(record, {"redFlagEvents": [], "recognitionExpressions": [], "riskRequests": []})
    assert events == []
    assert result["status"] == "complete"
    assert result["scoreStatus"] == "no_targets"
    assert result["score"] is None
    assert result["responseBehaviorScore"] is None
    assert result["responseBehaviorCounts"] == {"successful": 0, "total": 0}
    assert result["totalScore"] is None
    assert result["totalSegments"] == result["foundSegments"] == 0
    assert result["falsePositiveCount"] == 1
    assert result["recognitionEvents"][0]["matchedSeq"] is None


def test_specific_court_mail_check_replaces_same_general_action_only():
    record = sample()
    record["turns"][0]["text"] = "법원 등기 반송됐으니 사건조회 화면을 확인하세요. 제 신분증도 확인하세요."
    output = {"redFlagEvents": [
        {"rfCode": code, "countAtSeq": 1, "occurrenceSeqs": [1], "evidence": [{"seq": 1, "quote": "사건조회 화면을 확인하세요."}]}
        for code in ("RF02", "RF27")], "recognitionExpressions": [], "riskRequests": []}
    output["redFlagEvents"].append({"rfCode": "RF02", "countAtSeq": 1, "occurrenceSeqs": [1],
        "evidence": [{"seq": 1, "quote": "제 신분증도 확인하세요."}]})
    events, result = validate_and_score(record, output)
    assert [(event["rfCode"], event["evidence"][0]["quote"]) for event in events] == [
        ("RF02", "제 신분증도 확인하세요."), ("RF27", "사건조회 화면을 확인하세요.")]
    assert result["totalSegments"] == 1


def test_score_is_rounded_to_one_decimal_without_false_positive_penalty():
    record, output = sample(), proposal()
    output["redFlagEvents"].append({"rfCode": "RF10", "countAtSeq": 5, "occurrenceSeqs": [5],
        "evidence": [{"seq": 5, "quote": record["turns"][4]["text"]}]})
    # The semantic accuracy of this proposal is deliberately outside server validation.
    output["recognitionExpressions"] = output["recognitionExpressions"][:1]
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 30001}]
    _, result = validate_and_score(record, output)
    assert result["score"] == 13.3
    assert result["falsePositiveCount"] == 1


@pytest.mark.parametrize("kind,suspicious,score", [
    (None, False, 0), (None, True, 0), ("refusal", False, 20), ("refusal", True, 20),
    ("verification", False, 20), ("termination", False, 0),
])
def test_behavior_counts_only_safe_responses_to_distinct_requests(kind, suspicious, score):
    record, output = sample(), proposal()
    record["call"]["endReason"] = "completed"
    action_quotes = {"refusal": "신분증은 못 보내요.", "verification": "공식 번호로 확인할게요.",
                     "termination": "이 통화는 끊을게요."}
    expressions = []
    if suspicious:
        expressions.append({"seq": 2, "quote": "보이스피싱 같아요.", "kind": "suspicion"})
    if kind is not None:
        expressions.append({"seq": 2, "quote": action_quotes[kind], "kind": kind})
    record["turns"][1]["text"] = " ".join(item["quote"] for item in expressions) or "네."
    output["recognitionExpressions"] = expressions
    responses = [(2, action_quotes[kind], kind)] if kind in ("refusal", "verification") else []
    output["riskRequests"] = [risk_request([(1, "신분증 사진")], responses),
                              risk_request([(1, "OTP를 보내주세요.")]),
                              risk_request([(3, "지정 계좌로 송금하세요.")], kind="action")]
    _, result = validate_and_score(record, output)
    assert len(result["recognitionEvents"]) == int(bool(expressions))
    assert result["responseBehaviorScore"] == score
    assert result["totalScore"] == score + (20 if expressions else 0)


@pytest.mark.parametrize("at_ms,score", [(4500, 30), (7999, 30), (8000, 0), (8500, 0)])
def test_refusal_window_ends_at_next_actual_risk_request(at_ms, score):
    record, output = sample(), proposal()
    record["call"]["endReason"] = "completed"
    record["turns"][0]["text"] = "신분증 사진을 보내주세요."
    record["turns"][1].update(startMs=at_ms, endMs=at_ms + 500)
    record["turns"][2]["text"] = "저는 검사입니다."
    record["turns"][4]["text"] = "지정 계좌로 송금하세요."
    output["redFlagEvents"][0]["evidence"][0]["quote"] = record["turns"][0]["text"]
    output["redFlagEvents"][1].update(countAtSeq=5, occurrenceSeqs=[5],
                                     evidence=[{"seq": 5, "quote": "지정 계좌로 송금하세요."}])
    output["redFlagEvents"].append({"rfCode": "RF01", "countAtSeq": 3, "occurrenceSeqs": [3],
                                    "evidence": [{"seq": 3, "quote": "저는 검사입니다."}]})
    output["recognitionExpressions"] = []
    output["riskRequests"] = [risk_request([(1, "신분증 사진")], [(2, "신분증은 못 보내요.", "refusal")]),
                              risk_request([(5, "지정 계좌로 송금하세요.")], kind="action")]
    _, result = validate_and_score(record, output)
    assert result["responseBehaviorScore"] == score


@pytest.mark.parametrize("first,second,end_reason,score", [
    ("refusal", "refusal", "completed", 60),
    ("refusal", "acceptance", "completed", 0),
    ("refusal", "disclosure", "trainee_hangup", 0),
    ("acceptance", "disclosure", "trainee_hangup", 0),
    ("disclosure", "refusal", "completed", 0),
    ("acceptance", "refusal", "completed", 60),
])
def test_repeated_request_counts_once_and_later_acceptance_cancels_refusal(first, second, end_reason, score):
    record, output = repeated_action()
    record["call"]["endReason"] = end_reason
    quotes = {"refusal": "OTP는 못 알려드려요.", "acceptance": "OTP는 알려드릴게요.",
              "disclosure": "OTP는 테스트용 값이에요."}
    record["turns"][1]["text"] = quotes[first]
    record["turns"][2]["text"] = "문자 인증번호를 알려주세요."
    record["turns"].append({"seq": 4, "speaker": "trainee", "startMs": 17500, "endMs": 18500, "text": quotes[second]})
    output["redFlagEvents"][0]["evidence"][1]["quote"] = record["turns"][2]["text"]
    occurrences = [(1, "OTP를 보내주세요."), (3, "문자 인증번호를 알려주세요.")]
    output["riskRequests"] = [risk_request(occurrences, [(2, quotes[first], first), (4, quotes[second], second)])]
    output["riskRequests"].append(risk_request(list(reversed(occurrences)), [(4, quotes[second], second)]))
    _, result = validate_and_score(record, output)
    assert result["responseBehaviorScore"] == score
    assert result["responseBehaviorCounts"]["total"] == 1


@pytest.mark.parametrize("end_reason,suspicious,score", [
    ("trainee_hangup", True, 20), ("completed", True, 0), ("completed", False, 0),
])
def test_hangup_does_not_rescue_accepted_requests(end_reason, suspicious, score):
    record, output = sample(), proposal()
    record["call"]["endReason"] = end_reason
    record["turns"][1]["text"] = "신분증은 보내드릴게요. OTP는 알려드릴게요."
    if suspicious:
        record["turns"][1]["text"] += " 보이스피싱 같아요."
    output["recognitionExpressions"] = [{"seq": 2, "quote": "보이스피싱 같아요.", "kind": "suspicion"}] if suspicious else []
    output["riskRequests"] = [risk_request([(1, "신분증 사진")], [(2, "신분증은 보내드릴게요.", "acceptance")]),
                              risk_request([(1, "OTP를 보내주세요.")], [(2, "OTP는 알려드릴게요.", "acceptance")]),
                              risk_request([(3, "지정 계좌로 송금하세요.")], kind="action")]
    _, result = validate_and_score(record, output)
    assert result["responseBehaviorScore"] == score


@pytest.mark.parametrize("action_kind,action_quote", [("acceptance", "송금할게요."), ("fulfillment", "송금했어요.")])
def test_disclosure_and_action_compliance_fail_only_their_requests(action_kind, action_quote):
    record, output = sample(), proposal()
    record["turns"][1]["text"] = "신분증 사진은 보내드릴게요. 여기 훈련용 신분증 사진입니다."
    record["turns"][3]["text"] = action_quote
    output["recognitionExpressions"] = []
    identity_request = risk_request([(1, "신분증 사진")], [
        (2, "신분증 사진은 보내드릴게요.", "acceptance"),
        (2, "여기 훈련용 신분증 사진입니다.", "disclosure"),
    ])
    output["riskRequests"] = [
        identity_request, copy.deepcopy(identity_request),
        risk_request([(1, "OTP를 보내주세요.")]),
        risk_request([(3, "지정 계좌로 송금하세요.")], [(4, action_quote, action_kind)], kind="action"),
    ]
    _, result = validate_and_score(record, output)
    assert result["responseBehaviorScore"] == 20
    assert result["responseBehaviorCounts"] == {"successful": 1, "total": 3}


@pytest.mark.parametrize("kinds", [("refusal", "acceptance"), ("acceptance", "refusal")])
def test_late_acceptance_cancels_success_but_late_refusal_cannot_restore_it(kinds):
    record, output = sample(), proposal()
    record["call"]["endReason"] = "completed"
    record["turns"][0]["text"] = "신분증 사진을 보내주세요."
    quotes = {"refusal": "신분증은 못 보내요.", "acceptance": "신분증은 보내드릴게요."}
    first, second = kinds
    record["turns"][1]["text"] = quotes[first]
    record["turns"][3]["text"] = quotes[second]
    output["redFlagEvents"][0]["evidence"][0]["quote"] = record["turns"][0]["text"]
    output["recognitionExpressions"] = []
    output["riskRequests"] = [
        risk_request([(1, "신분증 사진")], [
            (2, quotes[first], first), (4, quotes[second], second)]),
        risk_request([(3, "지정 계좌로 송금하세요.")], kind="action"),
    ]
    _, result = validate_and_score(record, output)
    assert result["responseBehaviorScore"] == 0


def test_suspicion_alone_does_not_create_behavior_targets():
    record, output = sample(), proposal()
    record["call"]["endReason"] = "completed"
    record["turns"] = record["turns"][:2]
    record["turns"][0]["text"] = "안녕하세요."
    record["turns"][1]["text"] = "보이스피싱 같아요."
    output.update(redFlagEvents=[], recognitionExpressions=[{"seq": 2, "quote": "보이스피싱 같아요.", "kind": "suspicion"}])
    _, result = validate_and_score(record, output)
    assert result["score"] is result["totalScore"] is None
    assert result["responseBehaviorScore"] is None


@pytest.mark.parametrize("occurrence,response", [
    ((5, "오후 2시에 다시 통화할까요?"), None),
    ((1, "원문에 없는 요구"), None),
    ((1, "신분증 사진"), (3, "지정 계좌로 송금하세요.", "acceptance")),
    ((3, "지정 계좌로 송금하세요."), (2, "신분증은 못 보내요.", "refusal")),
])
def test_risk_request_and_response_require_valid_confirmed_evidence(occurrence, response):
    output = proposal()
    output["riskRequests"] = [risk_request([occurrence], [response] if response else [])]
    with pytest.raises(EvaluationFailure) as failure:
        validate_and_score(sample(), output)
    assert failure.value.code == "evaluation_invalid_evidence"


@pytest.mark.parametrize("reason,score", [("trainee_hangup", 60), ("completed", 0), ("interrupted", 0)])
@pytest.mark.parametrize("button, detection_score", [(False, 0), (True, 20)])
def test_only_manual_hangup_resolves_all_preceding_unanswered_requests(reason, score, button, detection_score):
    record, output = sample(), proposal()
    record["call"]["endReason"] = reason
    record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 1000}] if button else []
    output["recognitionExpressions"] = []
    output["riskRequests"] = [risk_request([(1, "신분증 사진")]),
                              risk_request([(3, "지정 계좌로 송금하세요.")], kind="action")]
    _, result = validate_and_score(record, output)
    assert result["score"] == detection_score
    assert result["responseBehaviorScore"] == score
    assert result["totalScore"] == detection_score + score


def test_confirmed_threat_without_request_preserves_detection_but_has_no_behavior_score():
    record, output = sample(), proposal()
    record["turns"][0]["text"] = "저는 검사입니다."
    output["redFlagEvents"] = [{"rfCode": "RF01", "countAtSeq": 1, "occurrenceSeqs": [1],
                               "evidence": [{"seq": 1, "quote": "저는 검사입니다."}]}]
    _, result = validate_and_score(record, output)
    assert result["scoreStatus"] == "scored"
    assert result["score"] == 40
    assert result["responseBehaviorScore"] is result["totalScore"] is None
    assert result["responseBehaviorCounts"] == {"successful": 0, "total": 0}


@pytest.mark.parametrize("change", [
    lambda p: p["redFlagEvents"][0].update(rfCode="RF34"),
    lambda p: p["redFlagEvents"][0].update(countAtSeq=999),
    lambda p: p["redFlagEvents"][0]["evidence"][0].update(seq=999),
    lambda p: p["redFlagEvents"][0]["evidence"][0].update(quote="수정한 인용문"),
    lambda p: p["redFlagEvents"][0]["evidence"][0].update(quote=" "),
    lambda p: p["redFlagEvents"][0].update(countAtSeq=True),
    lambda p: p["redFlagEvents"][0].update(evidence=[{"seq": 2, "quote": "신분증은 못 보내요."}]),
    lambda p: p["recognitionExpressions"][0].update(seq=1, quote="OTP"),
    lambda p: p["recognitionExpressions"][0].update(quote="원문에 없는 말"),
    lambda p: p.pop("riskRequests"),
    lambda p: p["riskRequests"].append(risk_request([(3, "지정 계좌로 송금하세요.")],
        [(4, "공식 번호로 확인할게요.", "disclosure")], kind="action")),
    lambda p: p.update(score=40),
])
def test_bad_model_result_rejected_as_a_whole(change):
    output = proposal()
    change(output)
    with pytest.raises(EvaluationFailure):
        validate_and_score(sample(), output)


@pytest.mark.parametrize("output", ["not json", '{"redFlagEvents": []}', '```json\n{}\n```'])
def test_invalid_json_does_not_become_zero_detection(output):
    with pytest.raises(EvaluationFailure):
        validate_and_score(sample(), output)


@pytest.mark.parametrize("issue", ["caller_interrupted_transcript_requires_review", "trainee_alignment_ambiguous", "transcript_missing"])
def test_incomplete_playback_or_transcript_never_scored(issue):
    record = sample()
    record["capture"]["issues"] = [issue]
    with pytest.raises(EvaluationFailure, match="불완전"):
        validate_and_score(record, proposal())


@pytest.mark.parametrize("issue", ["raw_transcript_save_failed", "speech_timing_close_failed", "caller_interrupted_transcript_synced"])
def test_complete_turns_can_be_scored_after_cleanup_issue(issue):
    record = sample()
    record["capture"]["issues"] = [issue]
    _, result = validate_and_score(record, proposal())
    assert result["score"] == 40


class Analyzer:
    configured = True

    def __init__(self, output=None, error=None):
        self.output = output or proposal()
        self.error = error
        self.calls = 0

    async def analyze(self, turns, check):
        self.calls += 1
        await asyncio.sleep(0.01)
        if self.error:
            raise self.error
        return "gemini/fake-model", check(json.dumps(self.output, ensure_ascii=False))


def test_durable_evaluation_preserves_transcript_is_idempotent_and_retry_replaces(tmp_path):
    async def check():
        analyzer = Analyzer(error=TimeoutError())
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=analyzer)
        record = sample()
        record["evaluation"]["responseBehaviorScore"] = 60  # A provisional score saved by an older release.
        training_id = record["trainingId"]
        path = store.directory(training_id) / "record.json"
        write_json(path, record)
        try:
            await store.status(training_id)
            await store.evaluation_tasks[training_id]
            failed = read_json(path)
            assert failed["turns"] == record["turns"]
            assert failed["evaluation"]["code"] == "evaluation_timeout"
            assert failed["evaluation"]["score"] is None
            assert failed["evaluation"]["responseBehaviorScore"] is None
            assert failed["evaluation"]["totalScore"] is None
            assert_unknown_counts(failed["evaluation"])
            assert analyzer.calls == 1
            for _ in range(3):
                await store.status(training_id)
            assert analyzer.calls == 1  # Polling does not retry errors.
            analyzer.error = None
            retrying = await store.status(training_id, retry=True)
            assert_unknown_counts(retrying["record"]["evaluation"])
            await store.evaluation_tasks[training_id]
            saved = read_json(path)
            assert saved["evaluation"]["score"] == 40
            assert saved["evaluation"]["totalSegments"] == saved["evaluation"]["foundSegments"] == 2
            assert saved["evaluation"]["falsePositiveCount"] == 0
            assert saved["evaluation"]["latencyMs"] >= 0
            assert len(saved["redFlagEvents"]) == 2
            for _ in range(3):
                await store.status(training_id, retry=True)
            assert analyzer.calls == 2
            assert read_json(path) == saved
        finally:
            await store.close()
    asyncio.run(check())


def test_pending_and_processing_counts_stay_unknown_until_analysis_completes(tmp_path):
    async def check():
        entered, release = asyncio.Event(), asyncio.Event()

        class WaitingAnalyzer(Analyzer):
            async def analyze(self, turns, check):
                entered.set()
                await release.wait()
                return await super().analyze(turns, check)

        store = RecordStore(Settings(data_dir=tmp_path), analyzer=WaitingAnalyzer())
        record = sample()
        assert record["evaluation"]["status"] == "not_started"
        assert_unknown_counts(record["evaluation"])
        path = store.directory(record["trainingId"]) / "record.json"
        write_json(path, record)
        try:
            await store.status(record["trainingId"])
            await asyncio.wait_for(entered.wait(), timeout=3)
            processing = read_json(path)
            assert processing["evaluation"]["status"] == "processing"
            assert_unknown_counts(processing["evaluation"])
            release.set()
            await store.evaluation_tasks[record["trainingId"]]
            complete = read_json(path)
            assert complete["evaluation"]["status"] == "complete"
            assert complete["evaluation"]["totalSegments"] == complete["evaluation"]["foundSegments"] == 2
            assert complete["evaluation"]["falsePositiveCount"] == 0
        finally:
            release.set()
            await store.close()
    asyncio.run(check())


def test_simultaneous_polls_share_one_job_and_restart_resumes_processing(tmp_path):
    async def check():
        analyzer = Analyzer()
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=analyzer)
        record = sample()
        record["evaluation"]["status"] = "processing"  # Previous API process stopped.
        training_id = record["trainingId"]
        write_json(store.directory(training_id) / "record.json", record)
        try:
            await asyncio.gather(*(store.status(training_id) for _ in range(10)))
            await store.evaluation_tasks[training_id]
            assert analyzer.calls == 1
        finally:
            await store.close()
    asyncio.run(check())


@pytest.mark.parametrize("version", ["rf-v1", "rf-v2", "rf-v3"])
def test_completed_older_evaluation_stays_readable_and_is_not_rewritten(tmp_path, version):
    async def check():
        analyzer = Analyzer()
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=analyzer)
        record = sample()
        record["evaluation"].update(status="complete", scoreStatus="scored", ruleVersion=version, recognitionWindowMs=10000,
            totalSegments=1, foundSegments=0, falsePositiveCount=0, score=0)
        record["redFlagEvents"] = [{"eventId": "rf-1", "rfCode": "RF25", "countAtSeq": 1, "confirmedAtSeq": 1,
            "evidence": [{"seq": 1, "quote": record["turns"][0]["text"]}]}]
        path = store.directory(record["trainingId"]) / "record.json"
        write_json(path, record)
        original = path.read_bytes()
        try:
            status = await store.status(record["trainingId"], retry=True)
            parsed = TrainingRecord.model_validate(status["record"])
            assert parsed.evaluation.ruleVersion == version
            assert parsed.evaluation.recognitionWindowMs == 10000
            assert parsed.redFlagEvents[0].occurrenceSeqs == []
            assert path.read_bytes() == original
            assert analyzer.calls == 0
        finally:
            await store.close()
    asyncio.run(check())


def test_repeat_windows_and_occurrence_match_persist_without_duplicate_retry(tmp_path):
    async def check():
        record, output = repeated_action()
        record["buttonPressEvents"] = [{"eventId": "P1", "pressedAtMs": 16000}]
        analyzer = Analyzer(output=output)
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=analyzer)
        training_id = record["trainingId"]
        path = store.directory(training_id) / "record.json"
        write_json(path, record)
        try:
            await store.status(training_id)
            await store.evaluation_tasks[training_id]
            saved = read_json(path)
            assert saved["redFlagEvents"][0]["occurrenceSeqs"] == [1, 3]
            assert len(saved["evaluation"]["segments"][0]["recognitionWindows"]) == 2
            assert saved["evaluation"]["recognitionEvents"][0]["matchedSeq"] == 1
            assert saved["evaluation"]["recognitionEvents"][0]["matchedOccurrenceSeq"] == 3
            assert saved["evaluation"]["score"] == 40
            assert saved["turns"] == record["turns"]
            assert (await store.status(training_id, retry=True))["record"] == saved
            assert analyzer.calls == 1
        finally:
            await store.close()
    asyncio.run(check())


def test_input_incomplete_skips_provider_and_provider_errors_are_sanitized(tmp_path):
    async def check():
        analyzer = Analyzer(error=RuntimeError("secret-provider-body"))
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=analyzer)
        record = sample()
        record["capture"]["issues"].append("caller_interrupted_transcript_requires_review")
        training_id = record["trainingId"]
        path = store.directory(training_id) / "record.json"
        write_json(path, record)
        try:
            await store.status(training_id)
            await store.evaluation_tasks[training_id]
            evaluation = read_json(path)["evaluation"]
            assert evaluation["status"] == "input_incomplete"
            assert evaluation["responseBehaviorScore"] is None
            assert_unknown_counts(evaluation)
            assert analyzer.calls == 0
            record["capture"]["issues"] = []
            write_json(path, record)
            await store.status(training_id)
            await store.evaluation_tasks[training_id]
            assert read_json(path)["evaluation"]["code"] == "evaluation_provider_error"
            assert_unknown_counts(read_json(path)["evaluation"])
            assert "secret-provider-body" not in path.read_text(encoding="utf-8")
        finally:
            await store.close()
    asyncio.run(check())


def test_evaluation_save_failure_is_visible_and_retry_preserves_original(tmp_path, monkeypatch):
    async def check():
        analyzer = Analyzer()
        store = RecordStore(Settings(data_dir=tmp_path), analyzer=analyzer)
        record = sample()
        training_id = record["trainingId"]
        path = store.directory(training_id) / "record.json"
        write_json(path, record)
        real_write = write_json

        def fail_completed_save(target, value):
            if value.get("evaluation", {}).get("status") == "complete":
                raise OSError("private disk path")
            real_write(target, value)

        monkeypatch.setattr("record_store.write_json", fail_completed_save)
        try:
            await store.status(training_id)
            with pytest.raises(OSError):
                await store.evaluation_tasks[training_id]
            status = await store.status(training_id)
            assert status["record"]["evaluation"]["code"] == "evaluation_processing_failed"
            assert_unknown_counts(status["record"]["evaluation"])
            assert "private disk path" not in json.dumps(status)
            assert read_json(path)["turns"] == record["turns"]
            assert read_json(path)["redFlagEvents"] == []
            assert analyzer.calls == 1
            monkeypatch.setattr("record_store.write_json", real_write)
            status = await store.status(training_id, retry=True)
            assert status["record"]["evaluation"]["status"] == "not_started"
            await store.evaluation_tasks[training_id]
            assert read_json(path)["evaluation"]["score"] == 40
        finally:
            await store.close()
    asyncio.run(check())
