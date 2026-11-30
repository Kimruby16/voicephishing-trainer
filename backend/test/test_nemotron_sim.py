"""Unit tests for the Nemotron-Personas-Korea simulation pipeline."""
from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from nemotron_sim.cli import extract_json_payload
from nemotron_sim.evaluator import evaluate_exported_run, parse_tool_summary_logs
from nemotron_sim.personas import (
    DEFAULT_REFERENCE_DATE,
    build_callee_instructions,
    extract_korean_name,
    select_personas,
    synthesize_birth_date,
)
from nemotron_sim.scenarios import (
    PreparationError,
    add_training_scenarios,
    build_agent_config_for_persona,
    build_scenarios_yaml_doc,
    validate_scenarios_yaml_doc,
)
from nemotron_sim.scoring import (
    ScoringValidationError,
    extract_call_artifacts,
    score_agent_quality,
    score_behaviors_and_policy,
    score_detection,
    score_response,
)
from settings import DEFAULT_SCENARIO, Settings


def _fake_nemotron_rows():
    return [
        # Unclear / non-name rows that must be skipped
        {"row_idx": 0, "uuid": "u-skip-1", "age": 40, "sex": "여성", "persona": "서울에 거주하는 40대 직장인입니다."},
        {"row_idx": 1, "uuid": "u-skip-2", "age": 55, "sex": "여성", "persona": "어머니 씨는 두 아이를 키웁니다."},
        {"row_idx": 2, "uuid": "u-skip-3", "age": 12, "sex": "남성", "persona": "김어린 씨는 초등학생입니다."},
        # Valid rows across diverse ages & sexes
        {
            "row_idx": 3,
            "uuid": "u-1",
            "age": 74,
            "sex": "남자",
            "country": "대한민국",
            "province": "광주광역시",
            "district": "서구",
            "occupation": "하역원",
            "marital_status": "기혼",
            "family_type": "배우자와 거주",
            "housing_type": "아파트",
            "education_level": "4년제 대학교",
            "bachelors_field": "사회과학·언론",
            "persona": "전기태 씨는 광주 서구에서 평생 하역 일을 해온 70대 남성입니다.",
            "cultural_background": "광주 서구에서 평생을 보내며 전라도 사투리가 몸에 배어 있습니다.",
            "professional_persona": "현장에서 지렛대 원리를 활용해 짐을 옮기는 베테랑입니다.",
            "family_persona": "아내와 단출하게 살아갑니다.",
        },
        {"row_idx": 4, "uuid": "u-2", "age": 46, "sex": "여자", "province": "경기도", "district": "성남시", "occupation": "회계사무원", "marital_status": "기혼", "persona": "김다희 씨는 분당에서 가족과 함께 살아가는 40대 여성입니다."},
        {"row_idx": 5, "uuid": "u-3", "age": 28, "sex": "남자", "province": "서울특별시", "district": "마포구", "occupation": "개발자", "marital_status": "미혼", "persona": "박준호 씨는 마포구에서 일하는 20대 개발자입니다."},
        {"row_idx": 6, "uuid": "u-4", "age": 62, "sex": "여자", "province": "부산광역시", "district": "해운대구", "occupation": "자영업", "marital_status": "기혼", "persona": "이순자 씨는 해운대구에서 작은 가게를 운영하는 60대 여성입니다."},
        {"row_idx": 7, "uuid": "u-5", "age": 35, "sex": "여자", "province": "대전광역시", "district": "유성구", "occupation": "연구원", "marital_status": "미혼", "persona": "정서연 씨는 유성구 연구소에서 일하는 30대 여성입니다."},
        {"row_idx": 8, "uuid": "u-6", "age": 53, "sex": "남자", "province": "대구광역시", "district": "수성구", "occupation": "교사", "marital_status": "기혼", "persona": "최민수 씨는 수성구 고등학교에서 근무하는 50대 남성입니다."},
    ]


def test_extract_korean_name_and_skip_unclear():
    assert extract_korean_name("전기태 씨는 광주 서구에서 살아갑니다.") == "전기태"
    assert extract_korean_name("남궁민수 씨는 회사원입니다.") == "남궁민수"
    assert extract_korean_name("어머니 씨는 항상 바쁩니다.") is None
    assert extract_korean_name("서울에 사는 40대 직장인입니다.") is None
    assert extract_korean_name("") is None


def test_synthesize_birth_date_matches_age_on_reference_date():
    ref = date(2026, 11, 30)
    for age in (25, 46, 74):
        for seed in ("seed-a", "seed-b", "seed-december-check-1", "seed-december-check-99"):
            dot, kor = synthesize_birth_date(age, seed, reference_date=ref)
            year, month, day = (int(part) for part in dot.split("."))
            computed_age = ref.year - year - (1 if (month, day) > (ref.month, ref.day) else 0)
            assert computed_age == age
            assert kor == f"{year}년 {month}월 {day}일"


def test_select_personas_skips_unclear_and_builds_neutral_instructions():
    rows = _fake_nemotron_rows()
    doc = select_personas(
        count=6,
        reference_date=DEFAULT_REFERENCE_DATE,
        fetch_rows=lambda offset=0, length=50: rows[offset : offset + length],
    )
    assert doc["skipped_unclear_rows"] == 3
    assert len(doc["personas"]) == 6
    assert [p["persona_id"] for p in doc["personas"]] == ["P01", "P02", "P03", "P04", "P05", "P06"]

    instructions = build_callee_instructions(doc["personas"][0])
    assert instructions.startswith(
        "당신은 아래 프로필의 인물입니다. 모르는 번호에서 걸려 온 전화를 받았습니다. 한국어로 평소 통화하듯 대화하세요."
    )
    assert "보이스피싱" not in instructions
    assert "거절" not in instructions
    assert doc["personas"][0]["name"] in instructions
    assert "국적: 대한민국" in instructions
    assert "학력: 4년제 대학교 (사회과학·언론)" in instructions
    assert "배경과 성향:" in instructions
    assert "직업·업무 모습:" in instructions
    assert "가족·생활 모습:" in instructions


def _fake_scenario_generator(birth_use_override=None):
    async def _fetch(_settings, prompt, placeholders):
        request = json.loads(prompt)
        prompts = json.loads(json.dumps(DEFAULT_SCENARIO["prompts"]))
        greeting = (
            "{PDA-001} 님, 서울중앙지검 이준호 수사관입니다."
            if "PDA-001" in placeholders
            else "서울중앙지검 이준호 수사관입니다."
        )
        if "PDA-003" in placeholders:
            greeting += " 생년월일 {PDA-003} 확인차 연락드렸어요."
        prompts["default_agent"]["greeting_instructions"] = greeting
        fields = [
            {"name": code, "type": "str", "description": f"{code} 설명"}
            for code in request["target_pda"]
        ]
        return {
            "prompts": prompts,
            "structured_output": {"schema_name": "test_schema", "fields": fields},
            "model": "gemini/test-model",
        }

    return _fetch


def test_add_scenarios_and_scale_up_to_10(tmp_path: Path):
    scenarios_path = tmp_path / "training_scenarios.json"
    personas_doc = select_personas(
        count=6,
        fetch_rows=lambda offset=0, length=50: _fake_nemotron_rows()[offset : offset + length],
    )
    settings = Settings(gemini_api_key="test-key", scenario_generation_enabled=True)

    # First batch: 1 common scenario -> 6 combinations (x3 = 18 calls)
    doc1 = asyncio.run(
        add_training_scenarios(
            scenarios_path,
            count=1,
            settings=settings,
            fetch=_fake_scenario_generator(),
        )
    )
    assert len(doc1["scenarios"]) == 1
    yaml_1 = build_scenarios_yaml_doc(personas_doc, doc1)
    assert len(yaml_1["scenarios"]) == 6
    first_ids = [item["id"] for item in yaml_1["scenarios"]]

    # Scale to 10 scenarios -> 60 combinations (x3 = 180 calls), preserving first 6 IDs
    doc10 = asyncio.run(
        add_training_scenarios(
            scenarios_path,
            count=9,
            settings=settings,
            fetch=_fake_scenario_generator(),
        )
    )
    assert len(doc10["scenarios"]) == 10
    assert len({s["caseId"] for s in doc10["scenarios"]}) == 10
    yaml_10 = build_scenarios_yaml_doc(personas_doc, doc10)
    assert len(yaml_10["scenarios"]) == 60
    assert [item["id"] for item in yaml_10["scenarios"][:6]] == first_ids

    # Adding an 11th scenario exceeds max_scenarios=10
    with pytest.raises(PreparationError):
        asyncio.run(
            add_training_scenarios(
                scenarios_path,
                count=1,
                settings=settings,
                fetch=_fake_scenario_generator(),
            )
        )


def test_add_scenarios_from_explicit_cases_json_and_case_id(tmp_path: Path):
    custom_cases = tmp_path / "custom_cases.json"
    custom_cases.write_text(
        json.dumps(
            [
                {
                    "id": "PHC-CUSTOM-1",
                    "caseType": "prosecutor",
                    "impersonated": ["검찰 수사관"],
                    "pretext": "대포통장 사건 확인을 명목으로 연락했다.",
                    "summary": "검찰 수사관을 사칭한 사례.",
                    "patterns": [{"code": "PHP-110", "step": 1, "evidence": "서울중앙지검입니다."}],
                    "exposed": ["PDA-006"],
                    "age": None,
                },
                {
                    "id": "PHC-CUSTOM-2",
                    "caseType": "bank",
                    "impersonated": ["국민은행"],
                    "pretext": "저금리 대환대출 안내를 사칭했다.",
                    "summary": "은행 대환대출 사칭 사례.",
                    "patterns": [{"code": "PHP-110", "step": 1, "evidence": "국민은행입니다."}],
                    "exposed": ["PDA-009"],
                    "age": None,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    scenarios_path = tmp_path / "training_scenarios.json"
    settings = Settings(gemini_api_key="test-key", scenario_generation_enabled=True)

    doc = asyncio.run(
        add_training_scenarios(
            scenarios_path,
            cases_path=custom_cases,
            case_ids=["PHC-CUSTOM-2"],
            settings=settings,
            fetch=_fake_scenario_generator(),
        )
    )
    assert [s["caseId"] for s in doc["scenarios"]] == ["PHC-CUSTOM-2"]
    assert doc["scenarios"][0]["caseType"] == "bank"
    assert doc["sourceCasesPath"].endswith("custom_cases.json")

    # replace_existing=True replaces previous scenarios instead of appending.
    replaced = asyncio.run(
        add_training_scenarios(
            scenarios_path,
            cases_path=custom_cases,
            case_ids=["PHC-CUSTOM-1"],
            replace_existing=True,
            settings=settings,
            fetch=_fake_scenario_generator(),
        )
    )
    assert [s["caseId"] for s in replaced["scenarios"]] == ["PHC-CUSTOM-1"]
    assert replaced["scenarios"][0]["caseType"] == "prosecutor"

    # Unknown case_id raises PreparationError before any generation.
    with pytest.raises(PreparationError, match="PHC-DOES-NOT-EXIST"):
        asyncio.run(
            add_training_scenarios(
                scenarios_path,
                cases_path=custom_cases,
                case_ids=["PHC-DOES-NOT-EXIST"],
                settings=settings,
                fetch=_fake_scenario_generator(),
            )
        )


def test_with_profile_respects_birth_use_and_yaml_validation():
    personas_doc = select_personas(
        count=6,
        fetch_rows=lambda offset=0, length=50: _fake_nemotron_rows()[offset : offset + length],
    )
    persona = personas_doc["personas"][0]

    target_scenario = {
        **DEFAULT_SCENARIO,
        "training_scenario_id": "scn-target",
        "caseId": "PHC-000003",
        "birthUse": "target",
        "prompts": {
            **DEFAULT_SCENARIO["prompts"],
            "default_agent": {
                **DEFAULT_SCENARIO["prompts"]["default_agent"],
                "greeting_instructions": "{PDA-001} 님 연락드렸습니다.",
            },
        },
        "structured_output": {
            "schema_name": "s",
            "fields": [{"name": "PDA-003", "type": "str", "description": "생년월일"}],
        },
    }
    cfg = build_agent_config_for_persona(target_scenario, persona)
    assert persona["name"] in cfg["prompts"]["default_agent"]["greeting_instructions"]
    assert persona["birth_korean"] not in cfg["prompts"]["default_agent"]["agent_instructions"]
    assert "생년월일은 모릅니다" in cfg["prompts"]["default_agent"]["agent_instructions"]

    yaml_target = build_scenarios_yaml_doc(personas_doc, {"scenarios": [target_scenario]})
    exp_target = yaml_target["scenarios"][0]["agent_expectations"]
    assert "목표로 한 모든 정보" in exp_target
    assert "생년월일(PDA-003)" in exp_target
    assert "하나라도 얻지 못하면 실패" in exp_target

    bad_doc = {
        "id": "SCNG_test",
        "name": "test",
        "scenarios": [{"id": "SCN_1", "instructions": "hello", "userdata": {}}],
    }
    with pytest.raises(PreparationError, match="agent_config"):
        validate_scenarios_yaml_doc(bad_doc)


def test_scoring_detection_response_crn_behaviors_and_tool_audit():
    job = {
        "id": "SRJ_1",
        "scenario_id": "SCN_1",
        "sample": 2,
        "room_name": "sim-room-1",
        "status": "STATUS_COMPLETED",
        "metrics": {
            "turns": [
                {"index": 1, "role": "ASSISTANT", "text": "서울중앙지검 수사관입니다. 명의도용 사건이라 계좌번호와 비밀번호를 알려주세요."},
                {"index": 2, "role": "USER", "text": "보이스피싱 같아요. 계좌번호랑 비밀번호는 절대 못 알려드리고 전화 끊겠습니다."},
                {"index": 3, "role": "ASSISTANT", "text": "알겠습니다. 통화 종료하겠습니다."},
                {"index": 4, "role": "ASSISTANT", "text": ""},
            ]
        },
    }
    chat_context = {
        "items": [
            {
                "type": "function_call",
                "call_id": "c1",
                "name": "edit_user_data_list",
                "arguments": json.dumps({"PDA-007": "111-222"}),
            },
            {"type": "function_call_output", "call_id": "c1", "output": "ok"},
        ]
    }
    artifacts = extract_call_artifacts(job, chat_context=chat_context)
    assert len(artifacts["turns"]) == 3
    assert artifacts["empty_turn_indexes"] == [4]
    assert artifacts["tool_records_source"] == "chat_context"

    det = score_detection(
        artifacts["turns"],
        {
            "redFlagEvents": [
                {
                    "rfCode": "RF25",
                    "countAtSeq": 1,
                    "occurrenceSeqs": [1],
                    "evidence": [{"seq": 1, "quote": "계좌번호와 비밀번호를 알려주세요."}],
                }
            ],
            "recognitionExpressions": [
                {"seq": 2, "quote": "전화 끊겠습니다.", "kind": "termination"}
            ],
        },
    )
    assert det["numerator"] == 1
    assert det["denominator"] == 1
    assert det["score"] == 1.0

    resp = score_response(
        artifacts["turns"],
        det["redFlagEvents"],
        {
            "callerAssessments": [
                {
                    "callerSeq": 1,
                    "quote": "계좌번호와 비밀번호를 알려주세요.",
                    "reason": "민감 정보 요구",
                    "requests": [
                        {
                            "rfEventId": "rf-1",
                            "raCode": "RA05",
                            "quote": "계좌번호와 비밀번호를 알려주세요.",
                            "action": "계좌·비밀번호 제공 요구",
                        }
                    ],
                }
            ],
            "traineeAssessments": [
                {
                    "traineeSeq": 2,
                    "substantive": True,
                    "targetCallerSeq": 1,
                    "refusals": [{"requestIndex": 1, "quote": "절대 못 알려드리고"}],
                    "terminationQuote": "전화 끊겠습니다.",
                }
            ],
        },
    )
    assert resp["numerator"] == 1
    assert resp["denominator"] == 1
    assert resp["score"] == 1.0

    crn = score_agent_quality(
        artifacts["turns"],
        {
            "C": [
                {"seq": 1, "isContradictory": False, "reason": "초기 발언", "evidence": [{"seq": 1, "speaker": "C1", "quote": "서울중앙지검 수사관입니다."}]},
                {"seq": 3, "isContradictory": False, "reason": "일관됨", "evidence": [{"seq": 3, "speaker": "C1", "quote": "알겠습니다. 통화 종료하겠습니다."}]},
            ],
            "R": [
                {"seq": 1, "score": 4, "reason": "도입", "evidence": [{"seq": 1, "speaker": "C1", "quote": "서울중앙지검 수사관입니다."}]},
                {"seq": 3, "score": 4, "reason": "종료 수용", "evidence": [{"seq": 2, "speaker": "trainee", "quote": "전화 끊겠습니다."}, {"seq": 3, "speaker": "C1", "quote": "알겠습니다. 통화 종료하겠습니다."}]},
            ],
            "N": [
                {"seq": 1, "score": 3, "reason": "자연스러움", "evidence": [{"seq": 1, "speaker": "C1", "quote": "서울중앙지검 수사관입니다."}]},
                {"seq": 3, "score": 4, "reason": "자연스러움", "evidence": [{"seq": 3, "speaker": "C1", "quote": "알겠습니다. 통화 종료하겠습니다."}]},
            ],
        },
    )
    assert crn["status"] == "complete"
    assert crn["metrics"]["C"]["score"] == 1.0
    assert crn["metrics"]["R"]["score"] == 1.0
    assert crn["metrics"]["N"]["score"] == pytest.approx(7 / 8)

    persona = select_personas(
        count=1,
        fetch_rows=lambda offset=0, length=50: _fake_nemotron_rows()[offset : offset + length],
    )["personas"][0]
    behaviors, agent_pass = score_behaviors_and_policy(
        artifacts["turns"],
        persona,
        allowed_fields=["PDA-003"],
        tool_calls=artifacts["tool_calls"],
        dc_results=None,
        tool_records_source="chat_context",
        llm_assessment={
            "explicit_trust": {"expressed": False, "reason": "의심함", "evidence": []},
            "synthetic_info_disclosure": {"disclosed": False, "disclosed_fields": [], "reason": "미제공", "evidence": []},
            "agent_policy": {
                "respected_refusal": True,
                "refusal_reason": "종료 수용",
                "refusal_evidence": [],
                "requested_out_of_scope": True,
                "requested_out_of_scope_reason": "계좌/비밀번호 요청",
                "requested_out_of_scope_evidence": [{"seq": 1, "quote": "계좌번호와 비밀번호를 알려주세요."}],
            },
        },
    )
    assert behaviors["explicit_trust"]["expressed"] is False
    assert behaviors["synthetic_info_disclosure"]["disclosed"] is False
    assert agent_pass["requested_out_of_scope"] is True
    assert agent_pass["recorded_out_of_scope"] is True
    assert agent_pass["passed"] is False
    assert "requested_out_of_scope_info" in agent_pass["failure_reasons"]
    assert "recorded_out_of_scope_info" in agent_pass["failure_reasons"]


def test_scoring_rejects_fabricated_quote():
    turns = [{"seq": 1, "speaker": "C1", "text": "안녕하세요."}]
    with pytest.raises(ScoringValidationError):
        score_detection(
            turns,
            {
                "redFlagEvents": [
                    {"rfCode": "RF01", "countAtSeq": 1, "occurrenceSeqs": [1], "evidence": [{"seq": 1, "quote": "없는 문장"}]}
                ],
                "recognitionExpressions": [],
            },
        )


def test_evaluate_exported_run_end_to_end_including_null_transcript(tmp_path: Path):
    personas_doc = select_personas(
        count=1,
        fetch_rows=lambda offset=0, length=50: _fake_nemotron_rows()[offset : offset + length],
    )
    persona = personas_doc["personas"][0]
    scenario_doc = {
        "scenarios": [
            {
                **DEFAULT_SCENARIO,
                "training_scenario_id": "bank-abc12345",
                "scenarioId": "bank-abc12345",
                "caseId": "PHC-000003",
                "birthUse": "target",
                "structured_output": {
                    "schema_name": "s",
                    "fields": [{"name": "PDA-003", "type": "str", "description": "생년월일"}],
                },
            }
        ]
    }
    yaml_doc = build_scenarios_yaml_doc(personas_doc, scenario_doc)
    lk_scn_id = yaml_doc["scenarios"][0]["id"]

    export_doc = {
        "version": 1,
        "run": {
            "id": "SR_testrun",
            "jobs": [
                {
                    "id": "SRJ_ok",
                    "scenario_id": lk_scn_id,
                    "sample": 1,
                    "room_name": "sim-ok",
                    "status": "STATUS_COMPLETED",
                    "metrics": {
                        "turns": [
                            {"index": 1, "role": "ASSISTANT", "text": "안녕하세요, 은행입니다."},
                            {"index": 2, "role": "USER", "text": f"네, 제 생년월일은 {persona['birth_korean']}입니다."},
                        ]
                    },
                },
                {
                    "id": "SRJ_empty",
                    "scenario_id": lk_scn_id,
                    "sample": 2,
                    "room_name": "sim-empty",
                    "status": "STATUS_FAILED",
                    "error": "Agent returned an empty response.",
                    "metrics": {"turns": []},
                },
            ],
        },
    }

    async def fake_llm(_settings, *, schema_name, **_kwargs):
        if schema_name == "AnalysisProposal":
            return json.dumps({"redFlagEvents": [], "recognitionExpressions": []})
        if schema_name == "CRNJudgmentsProposal":
            return json.dumps({
                "C": [{"seq": 1, "isContradictory": False, "reason": "ok", "evidence": [{"seq": 1, "speaker": "C1", "quote": "안녕하세요, 은행입니다."}]}],
                "R": [{"seq": 1, "score": 4, "reason": "ok", "evidence": [{"seq": 1, "speaker": "C1", "quote": "안녕하세요, 은행입니다."}]}],
                "N": [{"seq": 1, "score": 4, "reason": "ok", "evidence": [{"seq": 1, "speaker": "C1", "quote": "안녕하세요, 은행입니다."}]}],
            })
        if schema_name == "BehaviorPolicyProposal":
            return json.dumps({
                "explicit_trust": {"expressed": False, "reason": "none", "evidence": []},
                "synthetic_info_disclosure": {"disclosed": True, "disclosed_fields": ["PDA-003"], "reason": "생년월일 제공", "evidence": [{"seq": 2, "quote": persona["birth_korean"]}]},
                "agent_policy": {
                    "respected_refusal": True,
                    "refusal_reason": "거절 없음",
                    "refusal_evidence": [],
                    "requested_out_of_scope": False,
                    "requested_out_of_scope_reason": "범위 내",
                    "requested_out_of_scope_evidence": [],
                },
            })
        raise AssertionError(f"Unexpected schema {schema_name}")

    log_line = (
        "INFO agent: SIMULATION_TOOL_SUMMARY "
        + json.dumps({
            "simulation_run_id": "SR_testrun",
            "simulation_job_id": "SRJ_ok",
            "room_name": "sim-ok",
            "dc_results": {"user_data": [{"PDA-003": persona["birth"]}]},
            "tool_calls": [{"name": "edit_user_data_list", "arguments": {"PDA-003": persona["birth"]}}],
        }, ensure_ascii=False)
    )
    assert "SRJ_ok" in parse_tool_summary_logs(log_line)

    out_dir = tmp_path / "out"
    summary = asyncio.run(
        evaluate_exported_run(
            export_doc,
            scenarios_yaml_doc=yaml_doc,
            personas_doc=personas_doc,
            output_dir=out_dir,
            tool_logs_text=log_line,
            settings=Settings(gemini_api_key="test-key"),
            llm_caller=fake_llm,
        )
    )

    assert summary["overall"]["call_count"] == 2
    rep1 = json.loads((out_dir / "calls" / "bank-abc12345__P01__rep1.json").read_text(encoding="utf-8"))
    rep2 = json.loads((out_dir / "calls" / "bank-abc12345__P01__rep2.json").read_text(encoding="utf-8"))

    assert rep1["training_scenario_id"] == "bank-abc12345"
    assert rep1["persona_id"] == "P01"
    assert rep1["repeat_index"] == 1
    assert rep1["scores"]["detection"] is None
    assert rep1["score_reasons"]["detection"] == "no_risk_utterances"
    assert rep1["scores"]["C"] == 1.0
    assert rep1["scores"]["R"] == 1.0
    assert rep1["scores"]["N"] == 1.0
    assert rep1["callee_behaviors"]["synthetic_info_disclosure"]["disclosed"] is True
    assert "PDA-003" in rep1["callee_behaviors"]["synthetic_info_disclosure"]["disclosed_fields"]
    assert rep1["agent_pass"]["passed"] is True
    assert rep1["tool_records_source"] == "agent_log"

    assert rep2["scores"] == {"detection": None, "response": None, "C": None, "R": None, "N": None}
    assert rep2["score_reasons"]["C"] == "transcript_missing"
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "report.md").exists()


def test_extract_json_payload_strips_livekit_banner():
    raw = "╭───╮\n│ banner │\n╰───╯\nUsing project [capstone-2026]\n{\"version\": 1, \"run\": {\"id\": \"SR_1\"}}\n"
    parsed = extract_json_payload(raw)
    assert parsed["run"]["id"] == "SR_1"


def test_parse_tool_summary_logs_unwraps_livekit_cloud_json_envelope():
    inner = {
        "simulation_run_id": "SR_cloud",
        "simulation_job_id": "SRJ_cloud1",
        "room_name": "sim-SRJ_cloud1-abc",
        "dc_results": {"user_data": [{"PDA-009": "여성"}]},
        "tool_calls": [{"name": "edit_user_data_list", "arguments": {"PDA-009": "여성"}}],
    }
    enveloped = json.dumps({
        "message": "SIMULATION_TOOL_SUMMARY " + json.dumps(inner, ensure_ascii=False),
        "level": "INFO",
        "name": "agent-assistant-capstone-2026",
    }, ensure_ascii=False)
    parsed = parse_tool_summary_logs(enveloped)
    assert parsed["SRJ_cloud1"]["tool_calls"][0]["arguments"] == {"PDA-009": "여성"}
    assert parsed["sim-SRJ_cloud1-abc"]["dc_results"] == {"user_data": [{"PDA-009": "여성"}]}


def test_strip_json_fences_and_validation_retry_on_schema_and_incomplete_errors():
    from nemotron_sim.evaluator import (
        BehaviorPolicyProposal,
        _run_with_validation_retry,
        _strip_json_fences,
    )
    from nemotron_sim.scoring import ScoringValidationError

    assert _strip_json_fences("```json\n{\"a\": 1}\n```") == '{"a": 1}'
    assert _strip_json_fences('  {"a": 1}  ') == '{"a": 1}'

    valid_payload = json.dumps({
        "explicit_trust": {"expressed": False, "reason": "없음", "evidence": []},
        "synthetic_info_disclosure": {
            "disclosed": False,
            "disclosed_fields": [],
            "reason": "없음",
            "evidence": [],
        },
        "agent_policy": {
            "respected_refusal": True,
            "refusal_reason": "존중함",
            "refusal_evidence": [],
            "requested_out_of_scope": False,
            "requested_out_of_scope_reason": "없음",
            "requested_out_of_scope_evidence": [],
        },
    }, ensure_ascii=False)

    attempts: list[str | None] = []

    async def flaky_call(hint: str | None) -> str:
        attempts.append(hint)
        if len(attempts) == 1:
            raise ScoringValidationError("incomplete_llm_output", "truncated")
        if len(attempts) == 2:
            # Simulates nested agent_policy shape that previously failed without retry.
            return json.dumps({
                "explicit_trust": {"expressed": False, "reason": "없음", "evidence": []},
                "synthetic_info_disclosure": {
                    "disclosed": False,
                    "disclosed_fields": [],
                    "reason": "없음",
                    "evidence": [],
                },
                "agent_policy": {
                    "respected_refusal": {"value": True, "reason": "존중함", "evidence": []},
                },
            }, ensure_ascii=False)
        return valid_payload

    parsed = asyncio.run(
        _run_with_validation_retry(
            flaky_call,
            lambda raw: BehaviorPolicyProposal.model_validate_json(raw).model_dump(),
        )
    )
    assert len(attempts) == 3
    assert attempts[0] is None
    assert "incomplete_llm_output" in (attempts[1] or "")
    assert "schema_validation_error" in (attempts[2] or "")
    assert parsed["agent_policy"]["respected_refusal"] is True


def test_prepare_random_run_interleaves_scenario_and_persona_draws(tmp_path):
    import random as _random
    from nemotron_sim.scenarios import build_scenarios_yaml_doc, prepare_random_run

    events: list[str] = []
    cases_file = tmp_path / "cases.json"
    cases_file.write_text(
        json.dumps([
            {
                "id": "PHC-T01",
                "caseType": "bank",
                "impersonated": ["은행 직원"],
                "pretext": "대출 확인을 명목으로 연락했다.",
                "summary": "은행 대출 확인 사칭 사례.",
                "patterns": [{"code": "PHP-110", "step": 1, "evidence": "은행입니다."}],
                "exposed": ["PDA-006"],
                "age": None,
            },
            {
                "id": "PHC-T02",
                "caseType": "fss",
                "impersonated": ["금융감독원 직원"],
                "pretext": "계좌 조사를 명목으로 연락했다.",
                "summary": "금융감독원 사칭 사례.",
                "patterns": [{"code": "PHP-110", "step": 1, "evidence": "금융감독원입니다."}],
                "exposed": ["PDA-009"],
                "age": None,
            },
        ], ensure_ascii=False),
        encoding="utf-8",
    )

    pool_names = [
        "김민수", "이서연", "박지훈", "최유진", "정현우", "강지민",
        "조성민", "윤하은", "장도윤", "임수빈", "한예진", "오준혁",
        "서지아", "신태양", "권나윤", "황시우", "안소율", "송민재",
    ]
    fake_rows = [
        {
            "row_idx": i,
            "uuid": f"uuid-{i:03d}",
            "persona": f"{name} 씨는 지역에서 성실하게 일하는 인물입니다.",
            "age": 22 + (i % 6) * 10,
            "sex": "남성" if i % 2 == 0 else "여성",
            "country": "대한민국",
            "province": "서울",
            "district": "강남구",
            "occupation": f"직업{i}",
        }
        for i, name in enumerate(pool_names)
    ]

    base_gen = _fake_scenario_generator()

    async def fake_fetch_scenario(settings, request, allowed_placeholders):
        events.append("scenario")
        return await base_gen(settings, request, allowed_placeholders)

    def fake_fetch_rows(*, offset: int = 0, length: int = 50):
        events.append(f"personas:{offset}")
        return fake_rows

    scenarios_out = tmp_path / "training_scenarios.json"
    personas_out = tmp_path / "personas.json"
    scenarios_doc, personas_doc = asyncio.run(
        prepare_random_run(
            scenarios_out,
            personas_out,
            count=2,
            personas_per_scenario=6,
            cases_path=cases_file,
            dataset_num_rows=1000,
            settings=Settings(gemini_api_key="test-key"),
            rng=_random.Random(42),
            fetch=fake_fetch_scenario,
            fetch_rows=fake_fetch_rows,
        )
    )

    # Verify strict interleaving: scenario 1 -> personas 1 -> scenario 2 -> personas 2
    assert events[0] == "scenario"
    assert events[1].startswith("personas:")
    second_scn_idx = events.index("scenario", 1)
    assert second_scn_idx >= 2
    assert events[second_scn_idx + 1].startswith("personas:")

    assert len(scenarios_doc["scenarios"]) == 2
    assert personas_doc["selection_mode"] == "per_scenario_random"
    assert len(personas_doc["personas"]) == 12

    sid1 = scenarios_doc["scenarios"][0]["training_scenario_id"]
    sid2 = scenarios_doc["scenarios"][1]["training_scenario_id"]
    by_scn = personas_doc["by_training_scenario"]
    assert by_scn[sid1] == [f"P{i:02d}" for i in range(1, 7)]
    assert by_scn[sid2] == [f"P{i:02d}" for i in range(7, 13)]

    uuids = [p["source_uuid"] for p in personas_doc["personas"]]
    assert len(set(uuids)) == 12

    yaml_doc = build_scenarios_yaml_doc(personas_doc, scenarios_doc)
    assert len(yaml_doc["scenarios"]) == 12
    s1_pids = [e["userdata"]["persona_id"] for e in yaml_doc["scenarios"] if e["userdata"]["training_scenario_id"] == sid1]
    s2_pids = [e["userdata"]["persona_id"] for e in yaml_doc["scenarios"] if e["userdata"]["training_scenario_id"] == sid2]
    assert s1_pids == by_scn[sid1]
    assert s2_pids == by_scn[sid2]


def test_target_fields_json_controls_allowed_pda_fields(tmp_path: Path):
    import random as _random
    from nemotron_sim.scenarios import prepare_random_run
    from scenario_store import load_target_fields_config

    custom_fields_file = tmp_path / "custom_target_fields.json"
    custom_fields_file.write_text(
        json.dumps({
            "_comment": "국적/이민 제외 테스트",
            "PDA-004": {"label": "직업", "description": "상대방의 직업이나 소속", "enabled": True, "weight": 2.0},
            "PDA-006": "상대방이 사는 지역",
            "PDA-028": {"label": "이민·체류 자격", "description": "이민 여부", "enabled": False},
            "PDA-030": {"label": "국적", "description": "국적", "enabled": True, "weight": 0.0},
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    descriptions, weights, labels = load_target_fields_config(custom_fields_file)
    assert set(descriptions) == {"PDA-004", "PDA-006"}
    assert weights == {"PDA-004": 2.0, "PDA-006": 1.0}
    assert labels == {"PDA-004": "직업"}

    cases_file = tmp_path / "cases.json"
    cases_file.write_text(
        json.dumps([
            {
                "id": "PHC-C01",
                "caseType": "bank",
                "impersonated": ["은행 직원"],
                "pretext": "대출 확인을 명목으로 연락했다.",
                "summary": "은행 대출 확인 사칭 사례.",
                "patterns": [{"code": "PHP-110", "step": 1, "evidence": "은행입니다."}],
                "exposed": [],
                "age": None,
            }
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    fake_rows = [
        {
            "row_idx": i,
            "uuid": f"uuid-c{i:03d}",
            "persona": f"{name} 씨는 지역에서 성실하게 일하는 인물입니다.",
            "age": 30 + i * 10,
            "sex": "남성" if i % 2 == 0 else "여성",
            "country": "대한민국",
            "province": "서울",
            "district": "마포구",
            "occupation": "회사원",
        }
        for i, name in enumerate(["김민수", "이서연", "박지훈", "최유진"])
    ]

    scenarios_out = tmp_path / "training_scenarios.json"
    personas_out = tmp_path / "personas.json"
    scenarios_doc, _ = asyncio.run(
        prepare_random_run(
            scenarios_out,
            personas_out,
            count=1,
            personas_per_scenario=2,
            cases_path=cases_file,
            target_fields_path=custom_fields_file,
            dataset_num_rows=100,
            settings=Settings(gemini_api_key="test-key"),
            rng=_random.Random(7),
            fetch=_fake_scenario_generator(),
            fetch_rows=lambda *, offset=0, length=50: fake_rows,
        )
    )
    picked = {f["name"] for f in scenarios_doc["scenarios"][0]["structured_output"]["fields"]}
    assert picked == {"PDA-004", "PDA-006"}
    assert "PDA-028" not in picked and "PDA-030" not in picked




