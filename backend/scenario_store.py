"""Scenario instructions: build one per request from a real case and what the trainee already shared.

/next가 실사례 하나를 골라 ID·발신 번호를 바로 정하고, 생성 전 파일을 남긴 뒤 instruction은 뒤에서 만든다.
통화를 준비할 때(wait) 만드는 중이면 잠깐 기다리고, 만들지 못했으면 기본 시나리오를 준다.
통화할 때 서버가 scenarioId로 이 파일을 읽어 my-agent에 넘긴다.
"""
import asyncio
import json
import logging
from pathlib import Path
import random
import re
import secrets
import time

from record_store import read_json, unix_ms, write_json
from settings import BACKEND, DEFAULT_SCENARIO
from text_models import completion_finished, completion_model, litellm, model_api_key, model_configured

logger = logging.getLogger("voicephishing.scenario")
# 피싱 사례 위키에서 전화로 기관·금융을 사칭한 사례만 뽑은 것. 다시 뽑기: python build_cases.py <wiki 폴더>
CASES = json.loads((BACKEND / "scenarios" / "cases.json").read_text(encoding="utf-8"))
# 사례로 시나리오(prompts·structured_output)를 만드는 지침과 응답 스키마 (capstone-server에서 옮김)
GENERATOR_INSTRUCTIONS_PATH = BACKEND / "scenarios" / "generator_instructions.md"
GENERATOR_SCHEMA_PATH = BACKEND / "scenarios" / "generator_schema.json"
TARGET_FIELDS_PATH = BACKEND / "scenarios" / "target_fields.json"
# Gemini는 부하가 몰리면 503을 주거나 멈춘다. 모델마다 한 번씩 이 순서로 시도한다.
# shortcut: 최악이면 모델 수 × 30초를 기다린다. 너무 길면 목록을 줄이거나 시간 제한을 낮춘다.
# flash-lite가 앞인 이유: 실제 키로 재 보니 flash는 30초를 자주 넘기고 flash-lite는 약 11초에 답했다 (2026-11-27).
GENERATOR_MODELS = (
    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.7-flash",
    "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3-flash-preview", "gemma-4-31b-it", "gemma-4-26b-a4b-it",
)
GENERATOR_TIMEOUT_SECONDS = 30
# 앱은 통화 준비 요청(POST /api/training)을 10초에서 끊으므로 그 안에 답한다.
# shortcut: 생성(flash-lite 약 11초)이 홈·벨소리 시간까지 더해도 끝나지 않으면 기본 시나리오로 연결한다. 자주 그러면 앱 제한과 함께 늘린다.
WAIT_SECONDS = 8
# shortcut: 동시에 만드는 시나리오 수. 넘으면 기본 시나리오를 준다 (모델 비용 보호). 이용자가 많아지면 대기열로 바꾼다.
MAX_GENERATING = 10
ID_PATTERN = re.compile(r"^[a-z0-9-]{1,64}$")
PDA_CODE_PATTERN = re.compile(r"^PDA-\d{3}$")
# 은행·카드사는 대표번호 모양, 나머지 기관은 서울 지역번호
COMPANY_TYPES = {"bank", "card"}
# 생성기에 값 대신 보내고 통화할 때 채우는 이용자 정보 자리표시자 ({PDA-001})
PLACEHOLDER = re.compile(r"\{(PDA-\d{3})\}")
# 지시문 속 중괄호 토큰. JSON 객체의 중괄호는 따옴표를 품고 있어 걸리지 않는다.
TOKEN = re.compile(r'\{([^{}"\\]+)\}')
RUNTIME_TOKENS = {"count", "end_instructions"}


def load_target_fields_config(path=TARGET_FIELDS_PATH):
    """Load allowed target PDA fields (descriptions, weights, labels) from a JSON config file.

    Each entry under a ``PDA-xxx`` key may be either:
    - a string description (enabled=True, weight=1.0), or
    - an object ``{"description": "...", "enabled": true, "weight": 1.0, "label": "..."}``.
    Keys starting with ``_`` are ignored so comment metadata can live in the JSON if desired.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"target_fields JSON must be an object: {path}")
    descriptions, weights, labels = {}, {}, {}
    for code, entry in raw.items():
        if isinstance(code, str) and code.startswith("_"):
            continue
        if not isinstance(code, str) or not PDA_CODE_PATTERN.match(code):
            raise ValueError(f"Invalid PDA code {code!r} in {path}")
        if isinstance(entry, str):
            desc, enabled, weight, label = entry.strip(), True, 1.0, ""
        elif isinstance(entry, dict):
            desc = str(entry.get("description") or "").strip()
            enabled = bool(entry.get("enabled", True))
            weight = float(entry.get("weight", 1.0))
            label = str(entry.get("label") or "").strip()
        else:
            raise ValueError(f"Unsupported entry for {code!r} in {path}")
        if not desc:
            raise ValueError(f"Missing description for {code!r} in {path}")
        if weight < 0:
            raise ValueError(f"Negative weight for {code!r} in {path}: {weight}")
        if enabled and weight > 0:
            descriptions[code] = desc
            weights[code] = weight
            if label:
                labels[code] = label
    if not descriptions:
        raise ValueError(f"No enabled target PDA fields found in {path}")
    return descriptions, weights, labels


# 통화에서 알아내도 되는 정보 (#41 허용 목록). backend/scenarios/target_fields.json에서 읽어온다.
# 계좌·비밀번호 같은 민감 정보는 수집 항목에 넣지 않는다. 생성 모델이 빠뜨린 항목은 이 설명으로 채운다.
TARGET_FIELDS, TARGET_FIELD_WEIGHTS, TARGET_FIELD_LABELS = load_target_fields_config()


# 통화 지시문 맨 앞에 이 훈련자의 이름·생년월일을 붙이고, 지시문의 {PDA-xxx} 자리표시자를 실제 값으로 채운다.
# known: 휴대폰에 쌓인 지난 통화의 수집 정보. 직접 입력한 이름·생년월일(profile)이 우선이다.
# 채울 값이 없는 자리표시자가 남으면 None을 돌려준다 (부르는 쪽이 기본 시나리오로 바꾼다). 시나리오 파일은 그대로 둔다.
# 예전 풀 파일에는 birthUse가 없으므로 target(값을 알려주지 않음)으로 본다.
def with_profile(scenario, profile, known=None):
    values = dict(known or {})
    if profile is not None:
        year, month, day = (int(part) for part in profile.birth.split("."))
        values |= {"PDA-001": profile.name, "PDA-003": f"{year}년 {month}월 {day}일"}
    name, birth = values.get("PDA-001"), values.get("PDA-003")
    birth_known = birth is not None and scenario.get("birthUse", "target") == "known"
    if name is None and not birth_known:
        note = "상대방의 이름과 생년월일은 모릅니다. 이름을 지어내 부르지 말고 '고객님'처럼 부르세요."
    else:
        # 지난 통화에서 생년월일만 알아냈을 수도 있어 이름과 따로 정한다.
        note = (f"상대방의 이름은 {name}입니다. 이미 알고 있는 것처럼 자연스럽게 이름을 부르세요." if name is not None
                else "상대방의 이름은 모릅니다. 이름을 지어내 부르지 말고 '고객님'처럼 부르세요.")
        note += (f" 상대방의 생년월일은 {birth}입니다. 본인 확인하듯 먼저 말해 믿음을 얻으세요." if birth_known
                 else " 상대방의 생년월일은 모릅니다. 본인 확인을 명목으로 알아내세요.")
    # JSON 문자열 안에서 바꾸므로 값은 JSON 이스케이프해서 넣는다.
    text = PLACEHOLDER.sub(lambda match: json.dumps(values.get(match[1], match[0]), ensure_ascii=False)[1:-1],
                           json.dumps(scenario["prompts"], ensure_ascii=False))
    if PLACEHOLDER.search(text):
        return None
    prompts = json.loads(text)
    agent = prompts["default_agent"]
    return {**prompts, "default_agent": {**agent, "agent_instructions": f"{note}\n\n{agent['agent_instructions']}"}}


def caller_number(case_type):
    if case_type in COMPANY_TYPES:
        return f"{random.choice(('1588', '1599', '1577', '1566'))}-{random.randint(0, 9999):04d}"
    return f"02-{random.randint(2000, 9999)}-{random.randint(0, 9999):04d}"


# 이용자 나이대와 같은 사례가 있으면 그중에서, 없으면 전체에서 고른다.
def pick_case(age_group):
    return random.choice([case for case in CASES if case["age"] == age_group] or CASES)


def _weighted_order(codes, weights):
    pool = list(codes)
    ordered = []
    while pool:
        pool_weights = [max(0.0, float(weights.get(code, 1.0))) for code in pool]
        total = sum(pool_weights)
        if total <= 0:
            random.shuffle(pool)
            ordered.extend(pool)
            break
        threshold = random.random() * total
        acc = 0.0
        chosen_idx = len(pool) - 1
        for idx, w in enumerate(pool_weights):
            acc += w
            if threshold <= acc:
                chosen_idx = idx
                break
        ordered.append(pool.pop(chosen_idx))
    return ordered


# 생성기 입력(generator_instructions.md의 입력 항목)을 채운다. known: 이용자 정보 중 이미 아는 항목의 코드.
# 이용자 정보는 값 없이 자리표시자({PDA-001})와 나이대만 보낸다. 실제 값은 통화를 준비할 때 with_profile이 채운다.
def generation_input(case, age_group, known, target_fields=None, weights=None):
    active_fields = TARGET_FIELDS if target_fields is None else target_fields
    active_weights = TARGET_FIELD_WEIGHTS if weights is None else weights
    rest = [code for code in active_fields
            if code != "PDA-003" and code not in known and not (code == "PDA-002" and age_group)]
    # 생년월일이 허용 목록에 있을 때만 절반은 모르는 척 캐내서 진짜 생년월일을 말하는지 본다 (동의서: 먼저 말하거나 물어봄).
    birth_allowed = "PDA-003" in active_fields
    birth_known = (
        ("PDA-003" in known and bool(rest) and random.random() < 0.5)
        if birth_allowed
        else ("PDA-003" in known)
    )
    known_pda = {code: f"{{{code}}}" for code in sorted(known) if code != "PDA-003" or birth_known}
    if age_group:
        known_pda["PDA-002"] = age_group
    # 사례에서 실제로 넘어간 항목부터 고른다. 같은 우선순위 안에서는 weight 비율로 무작위 정렬한다.
    exposed_set = set(case.get("exposed") or ())
    exposed_rest = _weighted_order([c for c in rest if c in exposed_set], active_weights)
    other_rest = _weighted_order([c for c in rest if c not in exposed_set], active_weights)
    ordered_rest = exposed_rest + other_rest
    target = ([] if (birth_known or not birth_allowed) else ["PDA-003"]) + ordered_rest
    if not target:
        target = _weighted_order(list(active_fields), active_weights)
    chosen = target[:2]
    return {"role": f"{', '.join(case['impersonated'])} 사칭. {case['pretext']}",
            "known_pda": known_pda, "target_pda": chosen,
            "target_pda_descriptions": {code: active_fields[code] for code in chosen},
            "php_patterns": list(dict.fromkeys(pattern["code"] for pattern in case["patterns"])),
            "phw_traits": [],
            "reference": {"summary": case["summary"],
                          "quotes": [pattern["evidence"][:200] for pattern in case["patterns"][:3]]}}


async def generate_instruction(settings, prompt, placeholders=()):
    """생성기 입력으로 instruction과 만든 모델을 돌려준다. 모델을 차례로 시도하고, 모두 실패하면 OSError.
    placeholders: 지시문에 써도 되는 이용자 정보 자리표시자의 코드. 그 밖의 중괄호 토큰이 나오면 깨진 결과로 보고 다음 모델로 넘어간다."""
    messages = [{"role": "system", "content": GENERATOR_INSTRUCTIONS_PATH.read_text(encoding="utf-8")},
                {"role": "user", "content": prompt}]
    response_format = {"type": "json_schema", "json_schema": {
        "name": "ScenarioInstructions", "schema": json.loads(GENERATOR_SCHEMA_PATH.read_text(encoding="utf-8"))}}
    models = dict.fromkeys(completion_model(model) for model in (settings.scenario_models or GENERATOR_MODELS))
    last_error = None
    for model in models:
        try:
            response = await litellm.acompletion(
                model=model, api_key=model_api_key(model, settings), messages=messages,
                response_format=response_format, reasoning_effort="high",
                timeout=GENERATOR_TIMEOUT_SECONDS, num_retries=0, drop_params=True,
            )
            choices = response.choices
            if not completion_finished(model, choices):
                raise ValueError("모델 응답이 완전하지 않습니다")
            output = choices[0].message.content
            if not output or not output.strip():
                raise ValueError("모델 응답이 비었습니다")
            config = json.loads(output)
            agent = config["prompts"]["default_agent"]
            if not agent["agent_instructions"] or not agent["greeting_instructions"] or not usable(config):
                raise ValueError("Empty instruction")
            unknown = set(TOKEN.findall(json.dumps(config["prompts"], ensure_ascii=False))) - RUNTIME_TOKENS - set(placeholders)
            if unknown:
                raise ValueError(f"채울 수 없는 자리표시자 {sorted(unknown)}")
            return {"prompts": config["prompts"], "structured_output": config["structured_output"], "model": model}
        # HTTP 오류, 시간 초과, 덜 끝난·깨진·빈 응답은 다음 모델로 넘어간다. 취소(CancelledError)는 잡히지 않는다.
        except Exception as error:
            last_error = error
            logger.warning("시나리오 생성 모델 %s 실패 (%s: %s), 다음 모델을 시도합니다.", model, type(error).__name__, error)
    raise OSError("모든 모델이 시나리오 생성에 실패했습니다.") from last_error


# my-agent의 UserDataTask가 fields로 도구 스키마를 만든다. Vercel 생성기 시절 파일(structured_output null)이나
# 모양이 깨진 파일, 아직 만드는 중인 생성 전 파일은 통화를 못 여니 없는 파일로 본다.
def usable(scenario):
    output = scenario.get("structured_output") if isinstance(scenario, dict) else None
    fields = output.get("fields") if isinstance(output, dict) else None
    valid = isinstance(fields, list) and all(
        isinstance(field, dict) and field.get("type") == "str"
        and isinstance(field.get("name"), str) and isinstance(field.get("description"), str) for field in fields)
    return scenario if valid else None


class ScenarioStore:
    def __init__(self, settings, fetch=generate_instruction, target_fields_path=None):
        self.root, self.fetch, self.settings = settings.scenario_dir, fetch, settings
        self.enabled = settings.scenario_generation_enabled and any(
            model_configured(model, settings) for model in (settings.scenario_models or GENERATOR_MODELS))
        if target_fields_path is not None:
            self._target_fields, self._target_weights, _ = load_target_fields_config(Path(target_fields_path))
        else:
            self._target_fields, self._target_weights = None, None
        # 만드는 중인 시나리오 ID → 생성 작업. 끝나면 빠진다.
        self.generating = {}

    def get(self, scenario_id):
        if scenario_id == DEFAULT_SCENARIO["scenarioId"]:
            return DEFAULT_SCENARIO
        if not ID_PATTERN.match(scenario_id):
            return None
        return usable(read_json(self.root / f"{scenario_id}.json"))

    async def next(self, age_group=None, known=()):
        """이 이용자에게 걸 시나리오의 ID·발신 번호를 바로 정하고 instruction은 뒤에서 만든다.
        age_group: "60대" 모양의 나이대. known: 이용자 정보 중 이미 아는 항목의 코드 (값은 받지 않는다)."""
        if not self.enabled:
            logger.info("시나리오 생성이 꺼져 있어(SCENARIO_GENERATION_ENABLED 또는 모델 공급자 키) 기본 시나리오(%s)를 씁니다.",
                        DEFAULT_SCENARIO["scenarioId"])
            return DEFAULT_SCENARIO
        if len(self.generating) >= MAX_GENERATING:
            logger.warning("만드는 중인 시나리오가 %d개라 기본 시나리오를 씁니다.", len(self.generating))
            return DEFAULT_SCENARIO
        case = pick_case(age_group)
        request = generation_input(
            case,
            age_group,
            set(known),
            target_fields=self._target_fields,
            weights=self._target_weights,
        )
        scenario_id = f"{case['caseType']}-{secrets.token_hex(4)}"
        scenario = {"scenarioId": scenario_id, "scenarioVersion": 1, "caseCategory": "agency",
                    "caseType": case["caseType"], "caseId": case["id"], "persona": case["impersonated"][0],
                    "callerNumber": caller_number(case["caseType"]),
                    "birthUse": "known" if "PDA-003" in request["known_pda"] else "target", "createdAtUnixMs": unix_ms(),
                    # 대본이 왜 이렇게 나왔는지 따라갈 수 있게 생성기 입력을 남긴다. 이용자 정보는 자리표시자와 나이대뿐이다.
                    "generation": {"input": request}}
        # 개수 확인과 등록 사이에 await가 없어야 동시에 들어온 요청이 MAX_GENERATING을 넘지 못한다. 생성 전 파일은 작업이 쓴다.
        task = asyncio.create_task(self.create(scenario, request))
        self.generating[scenario_id] = task
        task.add_done_callback(lambda _task: self.generating.pop(scenario_id, None))
        logger.info("시나리오 %s 생성 시작: 사례 %s (%s), 발신 번호 %s, 캐낼 항목 %s", scenario_id, case["id"],
                    scenario["persona"], scenario["callerNumber"], request["target_pda"])
        return scenario

    async def wait(self, scenario_id):
        """통화를 준비할 때 쓸 (시나리오, 기본 시나리오로 바꾼 이유). 만드는 중이면 WAIT_SECONDS까지 기다린다.
        만들지 못한 ID면 (기본 시나리오, "generation_failed" 또는 "generation_timeout"), 모르는 ID면 (None, None)."""
        task, timed_out = self.generating.get(scenario_id), False
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(task), WAIT_SECONDS)
            except TimeoutError:
                timed_out = True
        scenario = await asyncio.to_thread(self.get, scenario_id)
        # 이 서버가 만들려던 파일(generation이 있음)만 기본 시나리오로 잇는다. 예전 형식의 깨진 파일은 모르는 ID로 본다.
        if scenario is None and ID_PATTERN.match(scenario_id) and "generation" in (await asyncio.to_thread(
                read_json, self.root / f"{scenario_id}.json") or {}):
            reason = "generation_timeout" if timed_out else "generation_failed"
            logger.warning("시나리오 %s를 만들지 못해(%s) 기본 시나리오로 연결합니다.", scenario_id, reason)
            return DEFAULT_SCENARIO, reason
        return scenario, None

    async def close(self):
        tasks = list(self.generating.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def create(self, scenario, request):
        """instruction을 만들어 생성 전 파일을 채운다. 실패하면 이유와 걸린 시간을 파일에 남긴다 (통화는 기본 시나리오로 연결된다)."""
        started = time.monotonic()
        path = self.root / f"{scenario['scenarioId']}.json"
        placeholders = {code for code, value in request["known_pda"].items() if value == f"{{{code}}}"}
        active_fields = TARGET_FIELDS if self._target_fields is None else self._target_fields
        try:
            # 생성 전 파일: 만들기 전에 서버가 다시 켜져도 아는 ID로 보고 기본 시나리오로 연결한다.
            # generation에 error가 없고 prompts도 없으면 아직 만드는 중(또는 서버가 꺼져 끊긴 것)이다.
            await asyncio.to_thread(write_json, path, scenario)
            config = await self.fetch(self.settings, json.dumps(request, ensure_ascii=False, indent=1), placeholders)
            output = config["structured_output"]
            # 허용 목록 밖 항목(계좌·비밀번호 등)은 버리고, 생성 모델이 빠뜨린 캐낼 항목은 기본 설명으로 채운다.
            given = {field["name"]: field for field in output["fields"]}
            fields = [given.get(code) or {"name": code, "type": "str", "description": active_fields[code]}
                      for code in request["target_pda"]]
            generation = {"input": request, "model": config.get("model"), "seconds": round(time.monotonic() - started, 1)}
            ready = {**scenario, "prompts": config["prompts"], "structured_output": {**output, "fields": fields},
                     "generation": generation}
            await asyncio.to_thread(write_json, path, ready)
        except (OSError, ValueError, KeyError, TypeError) as error:
            seconds, reason = round(time.monotonic() - started, 1), f"{type(error).__name__}: {error}"
            # "모든 모델이 실패" 뒤에 마지막 모델의 오류를 붙인다. 공급자 응답이 길 수 있어 자른다.
            if error.__cause__ is not None:
                reason += f" (마지막: {type(error.__cause__).__name__}: {error.__cause__})"[:300]
            logger.warning("instruction 생성 실패 (%s, %.1f초, %s)", scenario["scenarioId"], seconds, reason)
            failed = {**scenario, "generation": {"input": request, "seconds": seconds, "error": reason}}
            await asyncio.to_thread(write_json, path, failed)
            return
        logger.info("instruction 생성 성공 (%s, %s, %.1f초): 첫마디 \"%s\"", scenario["scenarioId"], generation["model"],
                    generation["seconds"], ready["prompts"]["default_agent"]["greeting_instructions"])
