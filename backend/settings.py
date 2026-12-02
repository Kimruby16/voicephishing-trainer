"""Shared configuration; import never changes the user's .env file."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
DEFAULT_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,https://localhost,"
    "http://localhost,capacitor://localhost"
)
DEFAULT_EVALUATION_MODEL = "gemini-3.5-flash-lite"
# 평가 모델 기본 순서. 모델마다 한 번씩 평가 시간 제한(RF_EVALUATION_TIMEOUT_SECONDS)으로 시도하고 실패하면 다음 모델로 넘어간다.
# 시나리오 생성 목록(scenario_store.GENERATOR_MODELS)에서 JSON 스키마 응답을 쓰는 Gemini 모델만 골랐다.
# shortcut: 최악이면 모델 수 × 제한 시간(기본 4 × 60초)을 기다린다. 너무 길면 RF_EVALUATION_MODEL로 목록을 줄인다.
DEFAULT_EVALUATION_MODELS = (DEFAULT_EVALUATION_MODEL, "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash")
# 예전 자체 에이전트가 finish.json을 확인하던 간격. 그 에이전트가 남긴 capture.json을 읽을 때만 쓴다.
AGENT_FINISH_POLL_MS = 250


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: BACKEND / "data" / "training")
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    agent_name: str = "assistant-capstone-2026"
    allowed_origins: tuple[str, ...] = tuple(DEFAULT_ORIGINS.split(","))
    host: str = "127.0.0.1"
    port: int = 3001
    gemini_api_key: str = field(default="", repr=False)
    # 쉼표로 나열한 모델 목록. 하나만 적으면 그 모델만 쓴다.
    evaluation_model: str = ",".join(DEFAULT_EVALUATION_MODELS)
    evaluation_timeout_seconds: float = 60
    evaluation_thinking_budget: int = -1
    behavior_evaluation_enabled: bool = True
    # 비면 evaluation_model 목록을 쓴다.
    behavior_evaluation_model: str = ""
    behavior_evaluation_timeout_seconds: float = 60
    scenario_dir: Path = field(default_factory=lambda: BACKEND / "data" / "scenarios")
    # 켜져 있고 모델 공급자 키가 있을 때 시나리오를 만든다.
    scenario_generation_enabled: bool = False
    scenario_models: tuple[str, ...] = ()

    @property
    def evaluation_models(self):
        return model_names(self.evaluation_model)

    @property
    def behavior_evaluation_models(self):
        return model_names(self.behavior_evaluation_model) or self.evaluation_models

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
            gemini_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", ""),
            evaluation_model=os.getenv("RF_EVALUATION_MODEL") or ",".join(DEFAULT_EVALUATION_MODELS),
            evaluation_timeout_seconds=float(os.getenv("RF_EVALUATION_TIMEOUT_SECONDS", "60")),
            evaluation_thinking_budget=int(os.getenv("RF_EVALUATION_THINKING_BUDGET", "-1")),
            behavior_evaluation_enabled=os.getenv("BEHAVIOR_EVALUATION_ENABLED", "true").lower() in ("true", "1", "yes"),
            behavior_evaluation_model=os.getenv("BEHAVIOR_EVALUATION_MODEL", ""),
            behavior_evaluation_timeout_seconds=float(os.getenv("BEHAVIOR_EVALUATION_TIMEOUT_SECONDS", "60")),
            scenario_dir=Path(os.getenv("SCENARIO_DATA_DIR", str(BACKEND / "data" / "scenarios"))).resolve(),
            scenario_generation_enabled=os.getenv("SCENARIO_GENERATION_ENABLED", "false").lower() in ("true", "1", "yes"),
            scenario_models=model_names(os.getenv("SCENARIO_MODELS", "")),
        )


def model_names(value):
    """쉼표로 나열한 모델 이름을 순서대로 돌려준다. 빈 칸은 뺀다."""
    return tuple(model.strip() for model in value.split(",") if model.strip())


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
