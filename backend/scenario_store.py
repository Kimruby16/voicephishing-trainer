"""Scenario instructions: keep a pool of unused instructions made by the Vercel generator on disk.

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
import urllib.error
import urllib.request

from record_store import read_json, unix_ms, write_json
from settings import BACKEND, DEFAULT_SCENARIO

logger = logging.getLogger("voicephishing.scenario")
PROMPTS_PATH = BACKEND / "scenarios" / "prompts.json"
ID_PATTERN = re.compile(r"^[a-z0-9-]{1,64}$")
# 안 쓴 instruction을 이 개수로 유지한다. 모자란 만큼만 Vercel을 부른다.
POOL_SIZE = 5
# 은행·카드사는 대표번호 모양, 나머지 기관은 서울 지역번호
COMPANY_TYPES = {"bank", "card"}


def caller_number(case_type):
    if case_type in COMPANY_TYPES:
        return f"{random.choice(('1588', '1599', '1577', '1566'))}-{random.randint(0, 9999):04d}"
    return f"02-{random.randint(2000, 9999)}-{random.randint(0, 9999):04d}"


def request_instruction(url, prompt, timeout):
    """Vercel /api/session에 prompt를 보내 instruction을 받는다. 같이 오는 LiveKit 입장권은 쓰지 않는다."""
    request = urllib.request.Request(url, data=json.dumps({"prompt": prompt}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            config = json.loads(json.load(response)["jobMetadataJsonString"])
    except urllib.error.HTTPError as error:
        # 로그에 Vercel이 돌려준 오류 내용까지 남긴다 (예: {"error":"Could not create session."})
        raise OSError(f"HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:200]}") from error
    agent = config["prompts"]["default_agent"]
    if not agent["agent_instructions"] or not agent["greeting_instructions"]:
        raise ValueError("Empty instruction")
    return {"prompts": config["prompts"], "structured_output": config.get("structured_output")}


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
    def __init__(self, settings, fetch=request_instruction):
        self.root, self.fetch = settings.scenario_dir, fetch
        self.url, self.timeout = settings.scenario_api_url, settings.scenario_api_timeout_seconds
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
        """안 쓴 instruction 하나를 "나감"으로 표시하고 돌려준다. 주소가 없거나 안 쓴 게 없으면 기본 시나리오."""
        if not self.url:
            logger.info("SCENARIO_API_URL이 비어 있어 기본 시나리오(%s)를 씁니다.", DEFAULT_SCENARIO["scenarioId"])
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
        if not self.url or self.filling:
            return
        self.filling = True
        try:
            missing = POOL_SIZE - len(await asyncio.to_thread(self.unused))
            if missing <= 0:
                return
            logger.info("안 쓴 instruction %d개 → %d개 생성 요청 (최대 %s초)", POOL_SIZE - missing, missing, self.timeout)
            await asyncio.gather(*(self.create() for _ in range(missing)))
        finally:
            self.filling = False

    async def create(self):
        """수법 하나를 랜덤으로 골라 Vercel로 instruction을 만들어 저장한다. 실패하면 로그만 남긴다."""
        prompt = random.choice(read_json(PROMPTS_PATH)["prompts"])
        case_type = prompt["id"].rsplit("-", 1)[0]
        started = time.monotonic()
        try:
            config = await asyncio.to_thread(self.fetch, self.url, prompt["prompt"], self.timeout)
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
