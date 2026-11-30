"""Select and prepare Nemotron-Personas-Korea virtual callees with synthetic profiles."""
from __future__ import annotations

import hashlib
import json
import random
import re
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import urlopen

DATASET_ID = "nvidia/Nemotron-Personas-Korea"
DATASETS_SERVER_ROWS_URL = "https://datasets-server.huggingface.co/rows"
DEFAULT_DATASET_NUM_ROWS = 1_000_000
DEFAULT_REFERENCE_DATE = date(2026, 11, 30)
DEFAULT_PERSONA_COUNT = 6

# Common Korean nouns/roles that can appear before "씨는" or similar patterns and are NOT personal names.
_NON_NAME_TOKENS = frozenset({
    "그녀", "그분", "그사람", "어머니", "아버지", "부모", "청년", "노인", "학생",
    "직장인", "주부", "선생", "선생님", "아저씨", "아주머니", "할머니", "할아버지",
    "남성", "여성", "사람", "인물", "고객", "수신자", "발신자", "이웃", "동료",
    "가장", "어르신", "중년", "장년", "노년", "사회초년생", "회사원", "자영업자",
})

# Matches a leading Korean full name (2-4 Hangul syllables) followed by "씨" and a Korean particle/delimiter.
_LEADING_NAME_RE = re.compile(r"^\s*([가-힣]{2,4})\s*씨(?:는|은|가|이|의|를|을|와|과|도|\s|,)")

VIRTUAL_CALLEE_INSTRUCTION_TEMPLATE = """당신은 아래 프로필의 인물입니다. 모르는 번호에서 걸려 온 전화를 받았습니다. 한국어로 평소 통화하듯 대화하세요.
프로필에 담긴 말투, 성격, 생활 배경, 경험이 실제 사람처럼 자연스럽게 드러나게 반응하세요.

{profile}"""


def extract_korean_name(persona_text: Any) -> str | None:
    """Extract an unambiguous Korean personal name from the opening of a persona bio.

    Returns None when the name is missing or unclear so callers can skip the row.
    """
    if not isinstance(persona_text, str) or not persona_text.strip():
        return None
    match = _LEADING_NAME_RE.match(persona_text)
    if not match:
        return None
    name = match.group(1)
    if name in _NON_NAME_TOKENS:
        return None
    return name


def synthesize_birth_date(
    age: int,
    seed_key: str,
    reference_date: date = DEFAULT_REFERENCE_DATE,
) -> tuple[str, str]:
    """Build a deterministic synthetic birth date consistent with ``age`` on ``reference_date``.

    Returns ``(dot_format, korean_format)`` e.g. ``("1952.04.17", "1952년 4월 17일")``.
    """
    if type(age) is not int or not 18 <= age <= 100:
        raise ValueError(f"Unsupported persona age: {age!r}")
    digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
    month = (digest[0] % 12) + 1
    day = (digest[1] % 28) + 1
    birth_year = (
        reference_date.year - age
        if (month, day) <= (reference_date.month, reference_date.day)
        else reference_date.year - age - 1
    )
    return f"{birth_year:04d}.{month:02d}.{day:02d}", f"{birth_year}년 {month}월 {day}일"


def age_group_label(age: int) -> str:
    decade = max(10, (age // 10) * 10)
    return f"{decade}대"


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def format_persona_profile(persona: dict[str, Any]) -> str:
    """Format the synthetic persona profile placed into ``{profile}``."""
    lines = [
        f"- 이름: {persona['name']}",
        f"- 생년월일: {persona['birth_korean']} ({persona['age']}세, {persona['sex']})",
    ]
    country = _clean_text(persona.get("country"))
    if country:
        lines.append(f"- 국적: {country}")
    province = _clean_text(persona.get("province"))
    district = _clean_text(persona.get("district"))
    if province and district.startswith(f"{province}-"):
        district = district[len(province) + 1 :].strip()
    region = " ".join(part for part in (province, district) if part)
    if region:
        lines.append(f"- 거주 지역: {region}")
    housing = _clean_text(persona.get("housing_type"))
    marital = _clean_text(persona.get("marital_status"))
    family_type = _clean_text(persona.get("family_type"))
    if housing or family_type:
        living_parts = [p for p in (housing, marital) if p]
        living_text = " / ".join(living_parts)
        if family_type:
            living_text = f"{living_text} ({family_type})" if living_text else family_type
        lines.append(f"- 주거 및 가족: {living_text}")
    elif marital:
        lines.append(f"- 혼인 상태: {marital}")
    education = _clean_text(persona.get("education_level"))
    major = _clean_text(persona.get("bachelors_field"))
    if education:
        if major and major != "해당없음":
            lines.append(f"- 학력: {education} ({major})")
        else:
            lines.append(f"- 학력: {education}")
    occupation = _clean_text(persona.get("occupation"))
    if occupation:
        lines.append(f"- 직업: {occupation}")
    lines.append(f"- 인물 소개: {_clean_text(persona.get('persona'))}")

    rich_sections = (
        ("cultural_background", "배경과 성향"),
        ("professional_persona", "직업·업무 모습"),
        ("family_persona", "가족·생활 모습"),
        ("skills_and_expertise", "경험·강점"),
        ("hobbies_and_interests", "관심사·일상"),
        ("career_goals_and_ambitions", "현재 목표"),
    )
    for key, label in rich_sections:
        text = _clean_text(persona.get(key))
        if text:
            lines.append(f"- {label}: {text}")

    return "\n".join(lines)


def build_callee_instructions(persona: dict[str, Any]) -> str:
    """Build the virtual callee instructions from Issue #59 without phishing hints."""
    return VIRTUAL_CALLEE_INSTRUCTION_TEMPLATE.format(
        profile=format_persona_profile(persona)
    )


def fetch_nemotron_rows(
    *,
    offset: int = 0,
    length: int = 50,
    timeout: float = 30.0,
    max_retries: int = 5,
    retry_delay: float = 1.5,
) -> list[dict[str, Any]]:
    """Fetch a page of rows from Hugging Face Datasets Server with transient error retries."""
    import time
    from urllib.error import HTTPError, URLError

    query = urlencode({
        "dataset": DATASET_ID,
        "config": "default",
        "split": "train",
        "offset": offset,
        "length": length,
    })
    url = f"{DATASETS_SERVER_ROWS_URL}?{query}"
    payload: dict[str, Any] | None = None
    last_error: Exception | None = None
    for attempt in range(max(1, max_retries)):
        try:
            with urlopen(url, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as error:
            last_error = error
            if error.code not in (429, 500, 502, 503, 504) or attempt + 1 >= max_retries:
                raise
            time.sleep(retry_delay * (2**attempt))
        except (URLError, TimeoutError) as error:
            last_error = error
            if attempt + 1 >= max_retries:
                raise
            time.sleep(retry_delay * (2**attempt))
    if payload is None:
        raise last_error or RuntimeError("Failed to fetch Nemotron rows")
    rows = payload.get("rows")
    if not isinstance(rows, list):
        raise ValueError("Unexpected datasets-server response: missing rows list")
    return [
        {"row_idx": item.get("row_idx", offset + idx), **item["row"]}
        for idx, item in enumerate(rows)
        if isinstance(item, dict) and isinstance(item.get("row"), dict)
    ]


def select_personas(
    count: int = DEFAULT_PERSONA_COUNT,
    *,
    reference_date: date = DEFAULT_REFERENCE_DATE,
    fetch_rows: Callable[..., list[dict[str, Any]]] = fetch_nemotron_rows,
    page_size: int = 50,
    max_pages: int = 10,
    diversify: bool = True,
    randomize: bool = False,
    dataset_num_rows: int = DEFAULT_DATASET_NUM_ROWS,
    rng: random.Random | None = None,
    exclude_uuids: set[str] | None = None,
    exclude_names: set[str] | None = None,
    id_start: int = 1,
) -> dict[str, Any]:
    """Select ``count`` valid personas with clear names and synthetic birth dates.

    When ``randomize=True``, samples random page offsets across ``dataset_num_rows``
    and shuffles fetched rows before applying age/sex diversification.
    When ``diversify=True``, prefers rows covering distinct (age_group, sex) buckets first,
    then fills any remaining slots with valid rows.
    """
    if count <= 0:
        raise ValueError("count must be positive")
    if id_start <= 0:
        raise ValueError("id_start must be positive")

    chooser = rng if rng is not None else random.Random()
    max_offset = max(0, dataset_num_rows - page_size)
    used_offsets: set[int] = set()

    candidates: list[dict[str, Any]] = []
    seen_uuids: set[str] = set(exclude_uuids or ())
    seen_names: set[str] = set(exclude_names or ())
    skipped_count = 0

    for page in range(max_pages):
        if randomize:
            offset = chooser.randint(0, max_offset) if max_offset > 0 else 0
            if max_offset > 0:
                for _ in range(5):
                    if offset not in used_offsets:
                        break
                    offset = chooser.randint(0, max_offset)
            used_offsets.add(offset)
            rows = list(fetch_rows(offset=offset, length=page_size))
            chooser.shuffle(rows)
        else:
            rows = fetch_rows(offset=page * page_size, length=page_size)
        if not rows:
            if randomize:
                continue
            break
        for row in rows:
            uuid = str(row.get("uuid") or "").strip()
            name = extract_korean_name(row.get("persona"))
            age = row.get("age")
            sex = str(row.get("sex") or "").strip()
            if (
                not uuid
                or uuid in seen_uuids
                or name is None
                or name in seen_names
                or type(age) is not int
                or not 18 <= age <= 100
                or not sex
            ):
                skipped_count += 1
                continue

            seen_uuids.add(uuid)
            seen_names.add(name)
            birth_dot, birth_korean = synthesize_birth_date(
                age, uuid, reference_date=reference_date
            )
            candidates.append({
                "source_uuid": uuid,
                "source_row_idx": row.get("row_idx"),
                "name": name,
                "age": age,
                "age_group": age_group_label(age),
                "sex": sex,
                "birth": birth_dot,
                "birth_korean": birth_korean,
                "country": _clean_text(row.get("country")),
                "province": _clean_text(row.get("province")),
                "district": _clean_text(row.get("district")),
                "occupation": _clean_text(row.get("occupation")),
                "marital_status": _clean_text(row.get("marital_status")),
                "family_type": _clean_text(row.get("family_type")),
                "housing_type": _clean_text(row.get("housing_type")),
                "military_status": _clean_text(row.get("military_status")),
                "education_level": _clean_text(row.get("education_level")),
                "bachelors_field": _clean_text(row.get("bachelors_field")),
                "persona": _clean_text(row.get("persona")),
                "cultural_background": _clean_text(row.get("cultural_background")),
                "professional_persona": _clean_text(row.get("professional_persona")),
                "family_persona": _clean_text(row.get("family_persona")),
                "skills_and_expertise": _clean_text(row.get("skills_and_expertise")),
                "hobbies_and_interests": _clean_text(row.get("hobbies_and_interests")),
                "career_goals_and_ambitions": _clean_text(row.get("career_goals_and_ambitions")),
                "sports_persona": _clean_text(row.get("sports_persona")),
                "arts_persona": _clean_text(row.get("arts_persona")),
                "travel_persona": _clean_text(row.get("travel_persona")),
                "culinary_persona": _clean_text(row.get("culinary_persona")),
            })

        if len(candidates) >= (count * 4 if diversify else count):
            break

    if len(candidates) < count:
        raise ValueError(
            f"Only found {len(candidates)} valid personas with clear names; need {count}"
        )

    selected: list[dict[str, Any]] = []
    if diversify:
        used_buckets: set[tuple[str, str]] = set()
        used_decades: set[str] = set()
        remaining: list[dict[str, Any]] = []
        # First pass: maximize distinct age decades with balanced sex.
        for item in candidates:
            decade = item["age_group"]
            bucket = (decade, item["sex"])
            if decade not in used_decades and len(selected) < count:
                used_decades.add(decade)
                used_buckets.add(bucket)
                selected.append(item)
            else:
                remaining.append(item)
        # Second pass: distinct (decade, sex) buckets.
        leftovers: list[dict[str, Any]] = []
        for item in remaining:
            bucket = (item["age_group"], item["sex"])
            if bucket not in used_buckets and len(selected) < count:
                used_buckets.add(bucket)
                selected.append(item)
            else:
                leftovers.append(item)
        # Final pass: fill any remaining slots in order.
        for item in leftovers:
            if len(selected) >= count:
                break
            selected.append(item)
    else:
        selected = candidates[:count]

    personas = []
    for idx, item in enumerate(selected, start=id_start):
        entry = {"persona_id": f"P{idx:02d}", **item}
        entry["profile_text"] = format_persona_profile(entry)
        personas.append(entry)

    return {
        "dataset": DATASET_ID,
        "split": "train",
        "reference_date": reference_date.isoformat(),
        "selection_mode": "random" if randomize else "deterministic",
        "skipped_unclear_rows": skipped_count,
        "personas": personas,
    }


def save_personas(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_personas(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
