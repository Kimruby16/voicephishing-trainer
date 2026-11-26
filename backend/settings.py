"""Shared configuration; import never changes the user's .env file."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
# 앱 자체 에이전트(agent.py)의 이름. LIVEKIT_AGENT_NAME을 이 값으로 두면 my-agent 대신 자체 에이전트로 통화한다.
OWN_AGENT_NAME = "voicephishing-trainer"
DEFAULT_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,https://localhost,"
    "http://localhost,capacitor://localhost"
)
DEFAULT_EVALUATION_MODEL = "gemini-3.5-flash-lite"
AGENT_FINISH_POLL_MS = 250


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: BACKEND / "data" / "training")
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    agent_name: str = "assistant-capstone-2026"
    allowed_origins: tuple[str, ...] = tuple(DEFAULT_ORIGINS.split(","))
    capture_wait_seconds: float = 45
    host: str = "127.0.0.1"
    port: int = 3001
    google_api_key: str = field(default="", repr=False)
    evaluation_model: str = DEFAULT_EVALUATION_MODEL
    evaluation_timeout_seconds: float = 60
    evaluation_thinking_budget: int = -1
    behavior_evaluation_enabled: bool = True
    behavior_evaluation_model: str = ""
    behavior_evaluation_timeout_seconds: float = 60
    scenario_dir: Path = field(default_factory=lambda: BACKEND / "data" / "scenarios")
    # 켜져 있고 google_api_key가 있을 때만 Gemini로 만든다. 아니면 기본 시나리오만 쓴다.
    scenario_generation_enabled: bool = False
    # 비어 있지 않으면 scenario_store.GENERATOR_MODELS보다 먼저 시도한다.
    scenario_model: str = ""

    @classmethod
    def from_env(cls):
        return cls(
            data_dir=Path(os.getenv("TRAINING_DATA_DIR", str(BACKEND / "data" / "training"))).resolve(),
            livekit_url=os.getenv("LIVEKIT_URL", ""),
            livekit_api_key=os.getenv("LIVEKIT_API_KEY", ""),
            livekit_api_secret=os.getenv("LIVEKIT_API_SECRET", ""),
            agent_name=os.getenv("LIVEKIT_AGENT_NAME", "assistant-capstone-2026"),
            allowed_origins=tuple(value.strip() for value in os.getenv("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",") if value.strip()),
            host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "3001")),
            google_api_key=os.getenv("GOOGLE_API_KEY", "") or os.getenv("GEMINI_API_KEY", ""),
            evaluation_model=os.getenv("RF_EVALUATION_MODEL", DEFAULT_EVALUATION_MODEL),
            evaluation_timeout_seconds=float(os.getenv("RF_EVALUATION_TIMEOUT_SECONDS", "60")),
            evaluation_thinking_budget=int(os.getenv("RF_EVALUATION_THINKING_BUDGET", "-1")),
            behavior_evaluation_enabled=os.getenv("BEHAVIOR_EVALUATION_ENABLED", "true").lower() in ("true", "1", "yes"),
            behavior_evaluation_model=os.getenv("BEHAVIOR_EVALUATION_MODEL", ""),
            behavior_evaluation_timeout_seconds=float(os.getenv("BEHAVIOR_EVALUATION_TIMEOUT_SECONDS", "60")),
            scenario_dir=Path(os.getenv("SCENARIO_DATA_DIR", str(BACKEND / "data" / "scenarios"))).resolve(),
            scenario_generation_enabled=os.getenv("SCENARIO_GENERATION_ENABLED", "false").lower() in ("true", "1", "yes"),
            scenario_model=os.getenv("SCENARIO_MODEL", ""),
        )


# 시나리오 파일(instruction + 수법 정보 + 발신 번호)에서 통화 기록에 남길 값을 꺼낸다.
# 수신 화면에는 모르는 번호처럼 번호만 뜨므로 표시 이름도 번호다.
def scenario_info(scenario):
    return {key: scenario[key] for key in ("scenarioId", "scenarioVersion", "caseCategory", "caseType")}


def caller_info(scenario):
    return {"callerId": "C1", "persona": scenario["persona"],
            "displayName": scenario["callerNumber"], "displayNumber": scenario["callerNumber"]}


# 시나리오 생성이 실패하거나 꺼져 있을 때 쓰는 기본 시나리오
DEFAULT_SCENARIO_PATH = BACKEND / "scenarios" / "default.json"
DEFAULT_SCENARIO = json.loads(DEFAULT_SCENARIO_PATH.read_text(encoding="utf-8"))
SCENARIO = scenario_info(DEFAULT_SCENARIO)
CALLER = caller_info(DEFAULT_SCENARIO)
