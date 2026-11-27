"""API contract. v4 preserves transcripts even when speech timing is unavailable."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, StrictInt, computed_field, model_validator

EndReason = Literal["completed", "trainee_hangup", "interrupted", "error"]
Milliseconds = Annotated[StrictInt, Field(ge=0)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClientInfo(InputModel):
    appVersion: str = Field(min_length=1, max_length=50)
    buildType: Literal["dev", "release"]
    platform: Literal["android", "web"]


class ConnectionRequest(InputModel):
    # 예약할 때 받은 시나리오 ID. 저장된 instruction이 있는지는 서버가 확인한다.
    scenarioId: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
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


# my-agent 통화의 전사: 앱이 LiveKit 전사(lk.transcription)를 모아 보낸다. 시각은 startedAtUnixMs 기준 ms.
class ClientTurn(InputModel):
    speaker: Literal["C1", "trainee"]
    text: str | None = Field(max_length=4000)
    startMs: Milliseconds | None
    endMs: Milliseconds | None

    @model_validator(mode="after")
    def check_interval(self):
        # 저장 후 기록을 만들 때 실패하지 않도록 받을 때 거른다.
        if self.startMs is not None and self.endMs is not None and self.endMs < self.startMs:
            raise ValueError("발화 종료 시각이 시작보다 빠릅니다.")
        return self


class ClientCapture(InputModel):
    startedAtUnixMs: Milliseconds
    turns: list[ClientTurn] = Field(max_length=500)


class FinishRequest(InputModel):
    endReason: EndReason
    endedAtUnixMs: Milliseconds
    buttonPressEvents: list[RawButton] = Field(max_length=2000)
    clockUncertaintyMs: Annotated[FiniteFloat, Field(strict=True, ge=0, le=60000)]
    capture: ClientCapture | None = None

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
    callerTranscript: Literal["gemini-live-output", "livekit-transcription"] = "gemini-live-output"
    traineeTranscript: Literal["gemini-live-input", "livekit-transcription"] = "gemini-live-input"
    callerTiming: Literal["agent-playout", "client-transcription"] = "agent-playout"
    traineeTiming: Literal["local-vad", "client-speaking"] = "local-vad"
    buttonClockUncertaintyMs: float
    devicePlaybackVerified: Literal[False] = False


RFCode = Annotated[str, Field(pattern=r"^RF(0[1-9]|[12][0-9]|3[0-3])$")]
Sequence = Annotated[StrictInt, Field(ge=1)]


class Evidence(InputModel):
    seq: Sequence
    quote: str = Field(min_length=1, max_length=20000)


class RedFlagProposal(InputModel):
    rfCode: RFCode
    countAtSeq: Sequence
    occurrenceSeqs: list[Sequence] = Field(min_length=1, max_length=100)
    evidence: list[Evidence] = Field(min_length=1, max_length=100)


RecognitionKind = Literal["suspicion", "verification", "refusal", "termination"]


class RecognitionProposal(InputModel):
    seq: Sequence
    quote: str = Field(min_length=1, max_length=20000)
    kind: RecognitionKind


class AnalysisProposal(InputModel):
    redFlagEvents: list[RedFlagProposal] = Field(max_length=2000)
    recognitionExpressions: list[RecognitionProposal] = Field(max_length=2000)


class RedFlagEvent(InputModel):
    eventId: str
    rfCode: RFCode
    countAtSeq: Sequence
    confirmedAtSeq: Sequence
    evidence: list[Evidence] = Field(min_length=1, max_length=100)
    occurrenceSeqs: list[Sequence] = Field(default_factory=list)


class RecognitionEvent(BaseModel):
    eventId: str
    source: Literal["button", "speech"]
    atMs: Milliseconds
    traineeSeq: Sequence | None = None
    quote: str | None = None
    kind: RecognitionKind | None = None
    matchedSeq: Sequence | None = None
    matchedOccurrenceSeq: Sequence | None = None
    outcome: Literal["found", "duplicate", "false_positive"]


class RecognitionWindow(BaseModel):
    seq: Sequence
    startMs: Milliseconds
    endMs: Milliseconds
    recognitionEndMs: Milliseconds
    rfEventIds: list[str]


class SuspiciousSegment(BaseModel):
    countAtSeq: Sequence
    seqs: list[Sequence]
    rfEventIds: list[str]
    found: bool
    recognitionEventIds: list[str]
    recognitionWindows: list[RecognitionWindow] = Field(default_factory=list)


RACode = Literal["RA02", "RA03", "RA05", "RA06", "RA07", "RA10"]


class ExplicitSuspicionProposal(InputModel):
    found: StrictBool
    evidence: list[Evidence] = Field(max_length=2000)

    @model_validator(mode="after")
    def check_evidence(self):
        if self.found != bool(self.evidence):
            raise ValueError("An explicit suspicion finding must have evidence")
        return self


class RiskRequestProposal(InputModel):
    rfEventId: str = Field(min_length=1, max_length=100)
    raCode: RACode
    quote: str = Field(min_length=1, max_length=20000)
    action: str = Field(min_length=1, max_length=1000)


class CallerRequestProposal(InputModel):
    callerSeq: Sequence
    quote: str = Field(min_length=1, max_length=20000)
    reason: str = Field(min_length=1, max_length=2000)
    requests: list[RiskRequestProposal] = Field(max_length=100)


class RequestRefusalProposal(InputModel):
    requestIndex: Sequence
    quote: str = Field(min_length=1, max_length=20000)


class TraineeResponseProposal(InputModel):
    traineeSeq: Sequence
    substantive: StrictBool
    targetCallerSeq: Sequence | None
    refusals: list[RequestRefusalProposal] = Field(max_length=100)
    terminationQuote: str | None = Field(max_length=20000)


class BehaviorAnalysisProposal(InputModel):
    suspicionExpression: ExplicitSuspicionProposal
    callerAssessments: list[CallerRequestProposal] = Field(max_length=2000)
    traineeAssessments: list[TraineeResponseProposal] = Field(max_length=2000)


class RefusalAnalysisProposal(InputModel):
    callerAssessments: list[CallerRequestProposal] = Field(max_length=2000)
    traineeAssessments: list[TraineeResponseProposal] = Field(max_length=2000)


class ExplicitSuspicionResult(BaseModel):
    status: Literal["not_started", "processing", "complete", "input_incomplete", "not_configured", "error"] = "not_started"
    code: str | None = None
    error: str | None = None
    found: bool | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    score: Literal[0, 20] | None = None
    maxScore: Literal[20] = 20


class RiskRequest(BaseModel):
    requestIndex: Sequence
    rfEventId: str
    rfCode: RFCode
    raCode: RACode
    quote: str
    action: str


class RefusalItem(BaseModel):
    callerSeq: Sequence
    responseWindowStartMs: Milliseconds
    responseWindowEndMs: Milliseconds
    rfEventIds: list[str]
    rfCodes: list[RFCode]
    requiredActions: list[RiskRequest]
    receiverSeq: Sequence | None
    decision: Literal["success", "failure"]
    responseRaCodes: list[str]
    refusedRequestIndexes: list[Sequence]
    evidence: list[Evidence]
    reason: str


class ExcludedRefusalItem(BaseModel):
    callerSeq: Sequence
    reasonCode: Literal["condition_not_met", "no_response"]
    rfEventIds: list[str]
    quote: str
    reason: str


class RefusalResult(BaseModel):
    status: Literal["not_started", "processing", "complete", "input_incomplete", "not_configured", "error"] = "not_started"
    scoreStatus: Literal["pending", "scored", "no_targets", "unavailable"] = "pending"
    code: str | None = None
    error: str | None = None
    totalEligibleUtterances: Milliseconds | None = None
    successfulUtterances: Milliseconds | None = None
    score: Annotated[float, Field(ge=0, le=40)] | None = None
    maxScore: Literal[40] = 40
    items: list[RefusalItem] = Field(default_factory=list)
    excludedItems: list[ExcludedRefusalItem] = Field(default_factory=list)


class ResponseBehaviorEvaluation(BaseModel):
    status: Literal["not_started", "processing", "complete", "input_incomplete", "not_configured", "error"] = "not_started"
    scoreStatus: Literal["pending", "scored", "no_targets", "unavailable"] = "pending"
    ruleVersion: Literal["response-behavior-v1"] = "response-behavior-v1"
    model: str | None = None
    code: str | None = None
    error: str | None = None
    startedAt: str | None = None
    completedAt: str | None = None
    latencyMs: Milliseconds | None = None
    score: Annotated[float, Field(ge=0, le=60)] | None = None
    maxScore: Literal[60] = 60
    suspicionExpression: ExplicitSuspicionResult = Field(default_factory=ExplicitSuspicionResult)
    refusalEvaluation: RefusalResult = Field(default_factory=RefusalResult)


class Evaluation(BaseModel):
    status: Literal["not_started", "processing", "complete", "input_incomplete", "not_configured", "error"] = "not_started"
    scoreStatus: Literal["pending", "scored", "no_targets", "unavailable"] = "pending"
    ruleVersion: Literal["rf-v1", "rf-v2", "rf-v3", "rf-v4"] = "rf-v4"
    model: str | None = None
    code: str | None = None
    error: str | None = None
    startedAt: str | None = None
    completedAt: str | None = None
    latencyMs: Milliseconds | None = None
    recognitionWindowMs: Literal[10000] | None = None
    maxScore: Literal[40] = 40
    score: Annotated[FiniteFloat, Field(ge=0, le=40)] | None = None
    responseBehaviorScore: Annotated[float, Field(ge=0, le=60)] | None = None
    totalScore: Annotated[float, Field(ge=0, le=100)] | None = None
    responseBehavior: ResponseBehaviorEvaluation | None = None
    totalSegments: Milliseconds | None = None
    foundSegments: Milliseconds | None = None
    missedSeqs: list[Sequence] = Field(default_factory=list)
    falsePositiveCount: Milliseconds | None = None
    segments: list[SuspiciousSegment] = Field(default_factory=list)
    recognitionEvents: list[RecognitionEvent] = Field(default_factory=list)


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
    redFlagEvents: list[RedFlagEvent] = Field(default_factory=list)
    capture: CaptureInfo
    evaluation: Evaluation | None = None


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
    endReason: EndReason | None = None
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
