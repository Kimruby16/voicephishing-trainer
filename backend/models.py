"""API contract. v4 preserves transcripts even when speech timing is unavailable."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictInt, computed_field, model_validator

EndReason = Literal["completed", "trainee_hangup", "interrupted", "error"]
Milliseconds = Annotated[StrictInt, Field(ge=0)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClientInfo(InputModel):
    appVersion: str = Field(min_length=1, max_length=50)
    buildType: Literal["dev", "release"]
    platform: Literal["android", "web"]


class ConnectionRequest(InputModel):
    scenarioId: Literal["scenario-prosecutor-01"]
    userId: UUID | None = None
    client: ClientInfo | None = None


class RecordingAccess(BaseModel):
    trainingId: UUID
    recordToken: str
    serverTimeUnixMs: StrictInt


class ConnectionResponse(BaseModel):
    serverUrl: str
    participantToken: str
    roomName: str
    participantIdentity: str
    recording: RecordingAccess


class RawButton(InputModel):
    eventId: str = Field(pattern=r"^P[1-9]\d{0,5}$")
    pressedAtUnixMs: Milliseconds


class FinishRequest(InputModel):
    endReason: EndReason
    endedAtUnixMs: Milliseconds
    buttonPressEvents: list[RawButton] = Field(max_length=2000)
    clockUncertaintyMs: Annotated[FiniteFloat, Field(strict=True, ge=0, le=60000)]

    @model_validator(mode="after")
    def check_buttons(self):
        ids = [event.eventId for event in self.buttonPressEvents]
        if len(ids) != len(set(ids)):
            raise ValueError("버튼 이벤트 ID가 중복되었습니다.")
        if any(event.pressedAtUnixMs > self.endedAtUnixMs for event in self.buttonPressEvents):
            raise ValueError("종료 이후의 버튼 입력은 저장할 수 없습니다.")
        return self


class Caller(BaseModel):
    callerId: str
    persona: str
    displayName: str
    displayNumber: str
    joinedAtMs: Milliseconds


class ScenarioInfo(BaseModel):
    scenarioId: str
    scenarioVersion: Annotated[StrictInt, Field(ge=1)]
    caseCategory: str
    caseType: str


class CallInfo(BaseModel):
    startedAt: str
    endedAt: str
    localDate: str
    endReason: EndReason


class Turn(BaseModel):
    seq: Annotated[StrictInt, Field(ge=1)]
    speaker: str
    startMs: Milliseconds | None
    endMs: Milliseconds | None
    text: str | None

    @model_validator(mode="after")
    def check_interval(self):
        if self.startMs is not None and self.endMs is not None and self.endMs < self.startMs:
            raise ValueError("Invalid speech interval")
        return self


class ButtonPress(BaseModel):
    eventId: str
    pressedAtMs: Milliseconds


class CaptureInfo(BaseModel):
    status: Literal["complete", "partial"]
    issues: list[str]
    callerTranscript: Literal["gemini-live-output"] = "gemini-live-output"
    traineeTranscript: Literal["gemini-live-input"] = "gemini-live-input"
    callerTiming: Literal["agent-playout"] = "agent-playout"
    traineeTiming: Literal["local-vad"] = "local-vad"
    buttonClockUncertaintyMs: float
    devicePlaybackVerified: Literal[False] = False


class TrainingRecord(BaseModel):
    schemaVersion: Literal[4] = 4
    trainingId: UUID
    userId: UUID
    client: ClientInfo | None
    scenario: ScenarioInfo
    callers: list[Caller]
    call: CallInfo
    turns: list[Turn]
    buttonPressEvents: list[ButtonPress]
    redFlagEvents: list = Field(default_factory=list, max_length=0)
    capture: CaptureInfo


class LegacyRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    schemaVersion: Literal[3]


class RecordStatus(BaseModel):
    status: Literal["recording", "processing", "saved", "partial", "error"]
    fileName: str | None = None
    record: TrainingRecord | LegacyRecord | None = None
    error: str | None = None
    code: str | None = None


class LiveConnectionStatus(BaseModel):
    status: Literal["connecting", "connected", "reconnecting", "retry_exhausted", "unavailable", "ended"]
    attempt: Annotated[StrictInt, Field(ge=0, le=3)] = 0
    retryMode: Literal["automatic", "manual"] = "automatic"
    maxAttempts: Literal[1, 3] = 3
    outageId: UUID | None = None
    updatedAtUnixMs: Milliseconds
    heartbeatAtUnixMs: Milliseconds
    nextRetryAtUnixMs: Milliseconds | None = None
    canRetry: bool = False
    code: str | None = None
    lastCommandId: UUID | None = None

    @model_validator(mode="after")
    def check_retry_budget(self):
        expected = 1 if self.retryMode == "manual" else 3
        if self.maxAttempts != expected or self.attempt > self.maxAttempts:
            raise ValueError("Retry mode and attempt budget do not match")
        return self

    @computed_field
    @property
    def failureSource(self) -> Literal["gemini_connection", "agent"] | None:
        if self.status in ("reconnecting", "retry_exhausted"):
            return "gemini_connection"
        return "agent" if self.status == "unavailable" else None

    @computed_field
    @property
    def retryTarget(self) -> Literal["gemini"] | None:
        return "gemini" if self.status in ("reconnecting", "retry_exhausted") else None


class ReconnectRequest(InputModel):
    requestId: UUID
    outageId: UUID


class ReconnectAccepted(BaseModel):
    status: Literal["accepted"] = "accepted"
    requestId: UUID
