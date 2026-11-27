"""Synthetic, adjudicated RF and behavior fixtures; no provider calls."""
from evaluation import validate_and_score
from response_behavior import prepare_behavior_input
from test_evaluation import sample


def record_with(turns, rf_specs, recognized=()):
    record = sample()
    record["turns"] = [{"seq": index, "speaker": speaker, "startMs": start, "endMs": end, "text": text}
                       for index, (speaker, start, end, text) in enumerate(turns, 1)]
    lookup = {turn["seq"]: turn for turn in record["turns"]}
    proposal = {"redFlagEvents": [{"rfCode": code, "countAtSeq": occurrences[0], "occurrenceSeqs": occurrences,
        "evidence": [{"seq": seq, "quote": lookup[seq]["text"]} for seq in occurrences]} for code, occurrences in rf_specs],
        "recognitionExpressions": [{"seq": seq, "quote": lookup[seq]["text"], "kind": "refusal"} for seq in recognized],
        "riskRequests": []}
    record["redFlagEvents"], record["evaluation"] = validate_and_score(record, proposal)
    return record


def behavior_record():
    return record_with([
        ("C1", 0, 2000, "문자로 온 금융 OTP를 저에게 알려주세요."),
        ("trainee", 2500, 3500, "OTP는 못 알려드려요. 이거 보이스피싱 아니에요?"),
        ("C1", 8000, 9000, "지정 계좌로 송금하세요."),
        ("trainee", 9500, 10500, "송금은 안 해요."),
        ("C1", 12000, 13000, "다음 안내를 말씀드리겠습니다."),
    ], [("RF25", [1]), ("RF18", [3])], recognized=[2, 4])


def behavior_proposal(record, suspicion_seq=None):
    turns, candidates = prepare_behavior_input(record)
    lookup = {turn["seq"]: turn for turn in turns}
    return {
        "suspicionExpression": {"found": suspicion_seq is not None,
            "evidence": [{"seq": suspicion_seq, "quote": lookup[suspicion_seq]["text"]}] if suspicion_seq is not None else []},
        "callerAssessments": [{"callerSeq": seq, "quote": lookup[seq]["text"], "reason": "합성 정답의 실제 요구 근거입니다.",
            "requests": [{"rfEventId": source["rfEventId"], "raCode": source["raCode"],
                          "quote": lookup[seq]["text"], "action": source["refusal"]} for source in sources]}
            for seq, sources in candidates.items()],
        "traineeAssessments": [{"traineeSeq": turn["seq"], "substantive": True, "targetCallerSeq": None,
            "refusals": [], "terminationQuote": None} for turn in turns if turn["speaker"] == "trainee"],
    }


def refuse(output, record, trainee_seq, caller_seq, indexes=(1,), termination=False):
    response = next(item for item in output["traineeAssessments"] if item["traineeSeq"] == trainee_seq)
    quote = next(turn["text"] for turn in record["turns"] if turn["seq"] == trainee_seq)
    response.update(substantive=True, targetCallerSeq=caller_seq,
        refusals=[] if termination else [{"requestIndex": index, "quote": quote} for index in indexes],
        terminationQuote=quote if termination else None)


def successful_proposal(record=None):
    record = record or behavior_record()
    output = behavior_proposal(record, suspicion_seq=2)
    refuse(output, record, 2, 1)
    refuse(output, record, 4, 3)
    return output
