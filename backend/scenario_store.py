"""Scenario instructions: keep a pool of unused instructions made by Gemini on disk.

안 쓴 instruction을 POOL_SIZE개 미리 만들어 두고, /next가 하나를 꺼내며 "나감"(issuedAtUnixMs) 표시를 한다.
한 번 나간 파일은 다시 나가지 않는다. 통화할 때 agent가 scenarioId로 파일을 꺼내 쓴다.
"""
import asyncio
import json
import logging
import random
import re
import secrets
import time

from google import genai
from google.genai import types

from record_store import read_json, unix_ms, write_json
from settings import BACKEND, DEFAULT_SCENARIO

logger = logging.getLogger("voicephishing.scenario")
PROMPTS_PATH = BACKEND / "scenarios" / "prompts.json"
# 수법 문장으로 시나리오(prompts·structured_output)를 만드는 Gemini 지침과 응답 스키마 (capstone-server에서 옮김)
GENERATOR_INSTRUCTIONS_PATH = BACKEND / "scenarios" / "generator_instructions.md"
GENERATOR_SCHEMA_PATH = BACKEND / "scenarios" / "generator_schema.json"
# Gemini는 부하가 몰리면 503을 주거나 멈춘다. 모델마다 한 번씩 이 순서로 시도한다.
# shortcut: 최악이면 모델 수 × 30초를 기다린다. 너무 길면 목록을 줄이거나 시간 제한을 낮춘다.
GENERATOR_MODELS = (
    "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
    "gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-31b-it", "gemma-4-26b-a4b-it",
)
GENERATOR_TIMEOUT_MS = 30_000
ID_PATTERN = re.compile(r"^[a-z0-9-]{1,64}$")
# 안 쓴 instruction을 이 개수로 유지한다. 모자란 만큼만 Gemini를 부른다.
POOL_SIZE = 5
# 은행·카드사는 대표번호 모양, 나머지 기관은 서울 지역번호
COMPANY_TYPES = {"bank", "card"}


def caller_number(case_type):
    if case_type in COMPANY_TYPES:
        return f"{random.choice(('1588', '1599', '1577', '1566'))}-{random.randint(0, 9999):04d}"
    return f"02-{random.randint(2000, 9999)}-{random.randint(0, 9999):04d}"


async def generate_instruction(settings, prompt):
    """수법 문장(prompt)으로 Gemini에 instruction을 만들게 한다. 모델을 차례로 시도하고, 모두 실패하면 OSError."""
    request_config = types.GenerateContentConfig(
        system_instruction=GENERATOR_INSTRUCTIONS_PATH.read_text(encoding="utf-8"),
        thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.HIGH),
        response_mime_type="application/json",
        response_json_schema=json.loads(GENERATOR_SCHEMA_PATH.read_text(encoding="utf-8")),
    )
    client = genai.Client(api_key=settings.google_api_key, vertexai=False, http_options=types.HttpOptions(
        api_version="v1beta", timeout=GENERATOR_TIMEOUT_MS,
        retry_options=types.HttpRetryOptions(attempts=1))).aio
    models = dict.fromkeys(model for model in (settings.scenario_model, *GENERATOR_MODELS) if model)
    last_error = None
    try:
        for model in models:
            try:
                response = await client.models.generate_content(model=model, contents=prompt, config=request_config)
                break
            # capstone-server처럼 어떤 실패든(HTTP 오류, 시간 초과, 깨진 응답) 다음 모델로 넘어간다. 취소(CancelledError)는 잡히지 않는다.
            except Exception as error:
                last_error = error
                logger.warning("시나리오 생성 모델 %s 실패 (%s: %s), 다음 모델을 시도합니다.", model, type(error).__name__, error)
        else:
            raise OSError("모든 Gemini 모델이 시나리오 생성에 실패했습니다.") from last_error
    finally:
        await client.aclose()
    candidates = response.candidates or []
    if not candidates or candidates[0].finish_reason != types.FinishReason.STOP:
        raise ValueError(f"Gemini 응답이 완전하지 않습니다 ({model})")
    if not response.text or not response.text.strip():
        raise ValueError(f"Gemini 응답이 비었습니다 ({model})")
    config = json.loads(response.text)
    logger.info("시나리오 생성 모델: %s", model)
    agent = config["prompts"]["default_agent"]
    if not agent["agent_instructions"] or not agent["greeting_instructions"]:
        raise ValueError("Empty instruction")
    return {"prompts": config["prompts"], "structured_output": config["structured_output"]}


# agent의 instructions: 역할·말투(agent_instructions) + 캐묻는 방식(task_instructions)
def agent_instructions(scenario):
    prompts = scenario["prompts"]
    parts = (prompts["default_agent"]["agent_instructions"], prompts.get("user_data_task", {}).get("task_instructions"))
    return "\n".join(part for part in parts if part)


# 통화가 연결되면 AI가 먼저 하는 첫마디 (질문 없이 진술문으로 끝내라는 규칙 포함)
def greeting_instructions(scenario):
    agent = scenario["prompts"]["default_agent"]
    parts = (f"통화를 시작하며 먼저 이렇게 인사하세요: {agent['greeting_instructions']}", agent.get("no_question_guardrail"))
    return "\n".join(part for part in parts if part)


class ScenarioStore:
    def __init__(self, settings, fetch=generate_instruction):
        self.root, self.fetch, self.settings = settings.scenario_dir, fetch, settings
        self.enabled = settings.scenario_generation_enabled and bool(settings.google_api_key)
        # 고르기와 "나감" 표시를 한 번에 해서 같은 파일이 두 번 나가지 않게 한다.
        self.lock = asyncio.Lock()
        # 채우기가 돌고 있으면 또 시작하지 않는다.
        self.filling = False

    def get(self, scenario_id):
        if scenario_id == DEFAULT_SCENARIO["scenarioId"]:
            return DEFAULT_SCENARIO
        if not ID_PATTERN.match(scenario_id):
            return None
        return read_json(self.root / f"{scenario_id}.json")

    def unused(self):
        """아직 나가지 않은 instruction. 먼저 만든 것부터."""
        scenarios = [read_json(path) for path in self.root.glob("*.json")]
        unused = [scenario for scenario in scenarios if scenario and "issuedAtUnixMs" not in scenario]
        return sorted(unused, key=lambda scenario: scenario.get("createdAtUnixMs", 0))

    async def next(self):
        """안 쓴 instruction 하나를 "나감"으로 표시하고 돌려준다. 생성이 꺼져 있거나 안 쓴 게 없으면 기본 시나리오."""
        if not self.enabled:
            logger.info("시나리오 생성이 꺼져 있어(SCENARIO_GENERATION_ENABLED 또는 GOOGLE_API_KEY) 기본 시나리오(%s)를 씁니다.",
                        DEFAULT_SCENARIO["scenarioId"])
            return DEFAULT_SCENARIO
        async with self.lock:
            unused = await asyncio.to_thread(self.unused)
            if not unused:
                logger.warning("안 쓴 instruction이 없어 기본 시나리오(%s)를 씁니다.", DEFAULT_SCENARIO["scenarioId"])
                return DEFAULT_SCENARIO
            scenario = {**unused[0], "issuedAtUnixMs": unix_ms()}
            await asyncio.to_thread(write_json, self.root / f"{scenario['scenarioId']}.json", scenario)
        logger.info("instruction 꺼냄: %s (%s), 발신 번호 %s, 남은 것 %d개", scenario["scenarioId"],
                    scenario["persona"], scenario["callerNumber"], len(unused) - 1)
        return scenario

    async def fill(self):
        """안 쓴 instruction이 POOL_SIZE개보다 모자라면 모자란 만큼 동시에 만든다."""
        if not self.enabled or self.filling:
            return
        self.filling = True
        try:
            missing = POOL_SIZE - len(await asyncio.to_thread(self.unused))
            if missing <= 0:
                return
            logger.info("안 쓴 instruction %d개 → %d개 생성 요청", POOL_SIZE - missing, missing)
            await asyncio.gather(*(self.create() for _ in range(missing)))
        finally:
            self.filling = False

    async def create(self):
        """수법 하나를 랜덤으로 골라 Gemini로 instruction을 만들어 저장한다. 실패하면 로그만 남긴다."""
        prompt = random.choice(read_json(PROMPTS_PATH)["prompts"])
        case_type = prompt["id"].rsplit("-", 1)[0]
        started = time.monotonic()
        try:
            config = await self.fetch(self.settings, prompt["prompt"])
            scenario = {"scenarioId": f"{prompt['id']}-{secrets.token_hex(4)}", "scenarioVersion": 1,
                        "caseCategory": "agency", "caseType": case_type, "promptId": prompt["id"],
                        "persona": prompt["label"], "callerNumber": caller_number(case_type),
                        "createdAtUnixMs": unix_ms(), **config}
            await asyncio.to_thread(write_json, self.root / f"{scenario['scenarioId']}.json", scenario)
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.warning("instruction 생성 실패 (%s, %.1f초, %s: %s)", prompt["id"],
                           time.monotonic() - started, type(error).__name__, error)
            return
        logger.info("instruction 생성 성공 (%.1f초): %s, 발신 번호 %s, 첫마디 \"%s\"", time.monotonic() - started,
                    scenario["scenarioId"], scenario["callerNumber"],
                    scenario["prompts"]["default_agent"]["greeting_instructions"])
