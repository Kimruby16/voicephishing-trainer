import pytest

from build_cases import age_group, case_type, convert


@pytest.mark.parametrize(("impersonated", "expected"), [
    (["서울중앙지검 수사관"], "prosecutor"), (["경찰청 사이버수사대"], "police"), (["금감원 직원"], "fss"),
    (["OO카드 배송원"], "card"), (["K은행"], "bank"), (["우체국 집배원"], "other"), (["딸"], None), (["일론 머스크"], None),
])
def test_case_type_by_impersonated_keywords(impersonated, expected):
    assert case_type(impersonated) == expected


@pytest.mark.parametrize(("value", "expected"), [("60대 초반", "60대"), ("48세", "40대"), ("26살", "20대"),
                                                 ("32", "30대"), ("고령층", None), (None, None),
                                                 ("1958년생", None), ("100세", None)])
def test_age_group(value, expected):
    assert age_group(value) == expected


CASE = {"id": "PHC-000001", "channel": "voice", "impersonated": ["검찰 수사관"], "pretext": "계좌가 범죄에 연루됐다",
        "summary": "02-123-4567로 전화해 https://evil.example 접속을 유도했다",
        "target_profile": [{"attribute": "PDA-002", "value": "68세"}],
        "patterns": [{"code": "PHP-220", "step": 2, "evidence": "계좌 1234567890 확인"},
                     {"code": "PHP-110", "step": 1, "evidence": "검찰입니다"}],
        "exposures": ["E1", "E2", "MISSING"]}
EXPOSURES = {"E1": {"attribute": "PDA-011"}, "E2": {"attribute": "PDA-007"}}


# 전화로 기관을 사칭한 사례만 남기고, 패턴은 순서대로, 번호·주소는 지운다.
def test_convert_keeps_voice_agency_cases_and_scrubs_numbers():
    assert convert(CASE, EXPOSURES) == {
        "id": "PHC-000001", "caseType": "prosecutor", "impersonated": ["검찰 수사관"],
        "pretext": "계좌가 범죄에 연루됐다", "summary": "[전화번호]로 전화해 [주소] 접속을 유도했다",
        "patterns": [{"code": "PHP-110", "step": 1, "evidence": "검찰입니다"},
                     {"code": "PHP-220", "step": 2, "evidence": "계좌 [번호] 확인"}],
        "exposed": ["PDA-007", "PDA-011"], "age": "60대"}


@pytest.mark.parametrize("change", [{"channel": "sms"}, {"impersonated": ["아들"]}, {"pretext": "저금리 대출을 권했다"},
                                    {"patterns": [{"code": "PHP-193", "step": 1, "evidence": "대환"}]}])
def test_convert_drops_other_channels_family_and_loan_cases(change):
    assert convert({**CASE, **change}, EXPOSURES) is None
