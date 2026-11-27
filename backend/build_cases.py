"""피싱 사례 위키(structured)에서 시나리오 생성에 쓸 실사례만 골라 scenarios/cases.json으로 만든다.

    python build_cases.py <wiki 폴더>   # cases.jsonl, exposures.jsonl이 있는 폴더

전화(voice·mixed)로 기관·금융을 사칭한 사례만 남긴다. 가족·지인·메신저·투자 사기는 사칭 대상 키워드에 걸리지 않아 빠지고,
대출 사기는 RF 평가 기준(RF01~RF33)과 맞지 않아 뺀다 (#41 범위 밖).
"""
import json
import re
import sys
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent / "scenarios" / "cases.json"
# 사칭 대상 → 기존 caseType. 앞에서부터 처음 맞는 것을 쓰고, 어디에도 안 맞으면 사례에서 뺀다.
CASE_TYPES = (
    ("prosecutor", ("검찰", "검사", "지검")),
    ("police", ("경찰", "사이버수사대", "공안")),
    ("fss", ("금융감독원", "금감원")),
    ("customs", ("관세청", "세관")),
    ("nts", ("국세청", "세무서")),
    ("nhis", ("건강보험",)),
    ("nps", ("국민연금", "연금공단")),
    ("card", ("카드",)),
    ("bank", ("은행", "농협", "금융회사", "금융사", "금융기관", "캐피탈")),
    ("other", ("수사기관", "수사관", "공공기관", "정부", "법원", "우체국", "주민센터", "보건소", "공단",
               "서민금융진흥원", "신용정보", "구청", "시청", "금융위원회")),
)
LOAN_LURE = "PHP-193"
# 사례 인용이 생성 프롬프트에 들어가므로 실제 번호·주소로 보이는 것은 지운다.
SCRUB = ((re.compile(r"https?://\S+|www\.\S+"), "[주소]"),
         (re.compile(r"\d{2,4}-\d{3,4}-\d{4}"), "[전화번호]"),
         (re.compile(r"\d{6,}"), "[번호]"))


def case_type(impersonated):
    text = " ".join(impersonated)
    return next((name for name, words in CASE_TYPES if any(word in text for word in words)), None)


# "60대 초반", "48세", "26살", "32" → "60대", "40대", "20대", "30대". 숫자가 없거나("고령층") 세 자리 이상("1958년생", "100세")이면 None.
def age_group(value):
    match = re.match(r"\s*(\d{2})(?!\d)\s*(대|세|살)?", value or "")
    return f"{int(match[1]) // 10 * 10}대" if match else None


def scrub(text):
    for pattern, replacement in SCRUB:
        text = pattern.sub(replacement, text)
    return text


def convert(case, exposures):
    kind = case_type(case["impersonated"])
    if (kind is None or case["channel"] not in ("voice", "mixed") or "대출" in case["pretext"]
            or any(pattern["code"] == LOAN_LURE for pattern in case["patterns"])):
        return None
    age = next((item["value"] for item in case["target_profile"] if item["attribute"] == "PDA-002"), None)
    return {
        "id": case["id"], "caseType": kind,
        "impersonated": [scrub(name) for name in case["impersonated"]],
        "pretext": scrub(case["pretext"]), "summary": scrub(case["summary"]),
        "patterns": [{"code": pattern["code"], "step": pattern["step"], "evidence": scrub(pattern["evidence"])}
                     for pattern in sorted(case["patterns"], key=lambda pattern: pattern["step"])],
        "exposed": sorted({exposures[key]["attribute"] for key in case["exposures"] if key in exposures}),
        "age": age_group(age),
    }


def main(wiki):
    read = lambda name: [json.loads(line) for line in (wiki / name).read_text(encoding="utf-8").splitlines() if line]
    exposures = {exposure["id"]: exposure for exposure in read("exposures.jsonl")}
    cases = [converted for case in read("cases.jsonl") if (converted := convert(case, exposures))]
    OUTPUT.write_text(json.dumps(cases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(cases)}건 → {OUTPUT}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
