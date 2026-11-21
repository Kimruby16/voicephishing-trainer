"""LiveKit participant backed by Gemini Live input and output transcription."""
import json
import logging
import os
from uuid import UUID

from dotenv import load_dotenv
from google.genai import types
from livekit import agents
from livekit.agents import Agent, AgentServer, AgentSession
from livekit.plugins import silero

from gemini_recovery import RecoveringRealtimeModel
from live_connection import LiveConnectionControl
from record_store import RecordStore
from scenario_store import ScenarioStore, agent_instructions, greeting_instructions
from settings import BACKEND, Settings
from training_capture import TrainingCapture

load_dotenv(BACKEND / ".env")
logger = logging.getLogger("voicephishing.agent")


# 시나리오 instruction대로 역할을 하고, 연결되면 먼저 첫마디를 한다.
class ScenarioAgent(Agent):
    def __init__(self, scenario):
        super().__init__(instructions=agent_instructions(scenario))
        self.greeting = greeting_instructions(scenario)

    async def on_enter(self):
        logger.info("첫마디 요청: %s", self.greeting.splitlines()[0])
        self.session.generate_reply(instructions=self.greeting)


def prewarm(proc: agents.JobProcess):
    proc.userdata["vad"] = silero.VAD.load(force_cpu=True)


server = AgentServer(setup_fnc=prewarm, shutdown_process_timeout=20)


@server.rtc_session(agent_name=os.getenv("LIVEKIT_AGENT_NAME", "voicephishing-trainer"))
async def training_call(ctx: agents.JobContext):
    metadata = json.loads(ctx.job.metadata or "{}")
    settings = Settings.from_env()
    scenario = ScenarioStore(settings).get(str(metadata.get("scenarioId", "")))
    if scenario is None:
        logger.error("시나리오 파일을 찾지 못해 통화를 시작하지 않습니다: %s", metadata.get("scenarioId"))
        raise ValueError("Unsupported scenario")
    training_id = str(UUID(metadata["trainingId"]))
    logger.info("통화 시작: 시나리오 %s (%s, %s, %s), 통화 기록 %s", scenario["scenarioId"], scenario["caseType"],
                scenario["persona"], scenario["callerNumber"], training_id)
    directory = RecordStore(settings).directory(training_id)
    await ctx.connect(auto_subscribe=agents.AutoSubscribe.AUDIO_ONLY)
    participant = await ctx.wait_for_participant()
    # This local model only detects speech boundaries. Gemini performs all STT.
    detector = ctx.proc.userdata["vad"]
    capture = TrainingCapture(directory, ctx.room, participant, detector)
    options = {"voice": "Puck", "api_version": "v1alpha", "input_audio_transcription": types.AudioTranscriptionConfig(),
               "output_audio_transcription": types.AudioTranscriptionConfig()}
    if os.getenv("GEMINI_LIVE_MODEL"):
        options["model"] = os.environ["GEMINI_LIVE_MODEL"]
    connection = LiveConnectionControl(directory, on_end=lambda: ctx.shutdown(reason="training_finished"))
    session = AgentSession(llm=RecoveringRealtimeModel(connection, **options), session_close_transcript_timeout=2)
    capture.attach_session(session)
    # 디버깅: Gemini가 내 말을 말로 알아듣는지. "말 시작"만 있고 "끝"이 없으면 소음 등으로 말이 끝난 걸 판단 못 한 것.
    session.on("user_state_changed", lambda event: logger.info(
        "Gemini 판단 - 사용자: %s → %s", event.old_state, event.new_state))
    session.on("agent_state_changed", lambda event: logger.info(
        "Gemini 판단 - AI: %s → %s", event.old_state, event.new_state))
    session.on("user_input_transcribed", lambda event: logger.info(
        "Gemini 받아쓰기(%s): \"%s\"", "최종" if event.is_final else "중간", event.transcript))

    async def save_capture():
        try:
            await connection.close()
        finally:
            await capture.finish(session)

    ctx.add_shutdown_callback(save_capture)
    await session.start(room=ctx.room, agent=ScenarioAgent(scenario))


if __name__ == "__main__":
    agents.cli.run_app(server)
