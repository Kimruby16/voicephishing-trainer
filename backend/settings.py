"""Shared configuration; import never changes the user's .env file."""
import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
DEFAULT_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,https://localhost,"
    "http://localhost,capacitor://localhost"
)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: BACKEND / "data" / "training")
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    agent_name: str = "voicephishing-trainer"
    allowed_origins: tuple[str, ...] = tuple(DEFAULT_ORIGINS.split(","))
    capture_wait_seconds: float = 45
    host: str = "127.0.0.1"
    port: int = 3001
    google_api_key: str = field(default="", repr=False)
    evaluation_model: str = "gemini-2.5-flash"
    evaluation_timeout_seconds: float = 60
    evaluation_thinking_budget: int = -1
    behavior_evaluation_enabled: bool = True
    behavior_evaluation_model: str = ""
    behavior_evaluation_timeout_seconds: float = 60

    @classmethod
    def from_env(cls):
        return cls(
            data_dir=Path(os.getenv("TRAINING_DATA_DIR", str(BACKEND / "data" / "training"))).resolve(),
            livekit_url=os.getenv("LIVEKIT_URL", ""),
            livekit_api_key=os.getenv("LIVEKIT_API_KEY", ""),
            livekit_api_secret=os.getenv("LIVEKIT_API_SECRET", ""),
            agent_name=os.getenv("LIVEKIT_AGENT_NAME", "voicephishing-trainer"),
            allowed_origins=tuple(value.strip() for value in os.getenv("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",") if value.strip()),
            host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "3001")),
            google_api_key=os.getenv("GOOGLE_API_KEY", "") or os.getenv("GEMINI_API_KEY", ""),
            evaluation_model=os.getenv("RF_EVALUATION_MODEL", "gemini-2.5-flash"),
            evaluation_timeout_seconds=float(os.getenv("RF_EVALUATION_TIMEOUT_SECONDS", "60")),
            evaluation_thinking_budget=int(os.getenv("RF_EVALUATION_THINKING_BUDGET", "-1")),
            behavior_evaluation_enabled=os.getenv("BEHAVIOR_EVALUATION_ENABLED", "true").lower() in ("true", "1", "yes"),
            behavior_evaluation_model=os.getenv("BEHAVIOR_EVALUATION_MODEL", ""),
            behavior_evaluation_timeout_seconds=float(os.getenv("BEHAVIOR_EVALUATION_TIMEOUT_SECONDS", "60")),
        )


SCENARIO = {"scenarioId": "scenario-prosecutor-01", "scenarioVersion": 1,
            "caseCategory": "agency", "caseType": "prosecutor"}
CALLER = {"callerId": "C1", "persona": "가상의 수사기관 직원",
          "displayName": "홍길동", "displayNumber": "010-1234-5678"}
