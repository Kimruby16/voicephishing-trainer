"""LiveKit participant backed by Gemini Live input and output transcription."""
import asyncio
import json
import logging
import os
import re
from uuid import UUID

from dotenv import load_dotenv
from google.genai import types
from livekit import agents
from livekit.agents import Agent, AgentServer, AgentSession, get_job_context
from livekit.agents.beta.tools import EndCallTool
from livekit.plugins import silero

from gemini_recovery import RecoveringRealtimeModel
from live_connection import LiveConnectionControl
from record_store import RecordStore
from scenario_store import ScenarioStore, agent_instructions, greeting_instructions
from settings import BACKEND, Settings
from training_capture import TrainingCapture

load_dotenv(BACKEND / ".env")
logger = logging.getLogger("voicephishing.agent")


MAX_CALL_SECONDS = 7 * 60
# 앱(frontend/src/hooks/useTrainingFlow.ts)이 이 topic의 데이터를 받으면 사용자가 끊을 때와 같은 종료 처리(/finish)를 한다.
CALL_END_TOPIC = "call-end"

# Gemini가 작별 인사만 하고 end_call을 빠뜨릴 때가 있어서, AI 말의 마지막 문장이 작별 인사면 agent가 직접 끊는다.
FAREWELLS = ("통화 감사합니다", "연락드리겠습니다", "연락 드리겠습니다", "수고하십시오", "수고하세요", "들어가세요",
             "안녕히", "끊겠습니다", "좋은 하루")


# 마지막 문장이 작별 표현이거나, 감사 인사로 끝나고 질문이 없으면 작별 인사로 본다.
# ("확인 감사합니다. 그럼 계좌번호를 알려주시겠어요?"처럼 질문이 이어지면 계속 통화한다)
def is_farewell(text):
    sentences = [sentence.strip() for sentence in re.split(r"[.!?]", text) if sentence.strip()]
    if not sentences:
        return False
    last = sentences[-1]
    thanks = last.endswith(("감사합니다", "고맙습니다")) and "?" not in text
    return thanks or any(word in last for word in FAREWELLS)


TIME_LIMIT_INSTRUCTIONS ="통화를 마칠 시간입니다. 질문하지 말고 한두 문장으로 자연스럽게 통화를 마무리하세요."


# Vercel 시나리오의 end_call_tool 설정으로 LiveKit EndCallTool을 만든다. 설정이 없으면 LiveKit 기본값을 쓴다.
# 방을 지우면 앱이 종료 신호를 못 받고 바로 끊기므로 delete_room=False. 첫인사 중에는 끊지 못하게 한다.
def end_call_tool(scenario):
    config = scenario["prompts"]["default_agent"].get("end_call_tool", {})
    return EndCallTool(extra_description=config.get("extra_description", ""),
                       end_instructions=config.get("end_instructions", "say goodbye to the user"),
                       delete_room=False, ignore_on_enter=True)


# 시나리오 instruction대로 역할을 하고, 연결되면 먼저 첫마디를 한다.
class ScenarioAgent(Agent):
    def __init__(self, scenario):
        super().__init__(instructions=agent_instructions(scenario), tools=[end_call_tool(scenario)])
        self.greeting = greeting_instructions(scenario)
        self.ended = False

    async def on_enter(self):
        logger.info("첫마디 요청: %s", self.greeting.splitlines()[0])
        self.session.generate_reply(instructions=self.greeting)

    # 앱에 종료 신호를 보내면 앱이 /finish로 종료 정보를 저장하고 방에서 나간다.
    async def hang_up(self, reason):
        if self.ended:
            logger.info("[통화 종료] 이미 끝낸 통화라 넘어감 (%s)", reason)
            return
        self.ended = True
        logger.info("AI가 통화를 끝냄 (%s)", reason)
        try:
            await get_job_context().room.local_participant.publish_data(b"end", reliable=True, topic=CALL_END_TOPIC)
            logger.info("[통화 종료] 앱에 종료 신호 보냄 (topic=%s) → 앱이 /finish를 보내야 함", CALL_END_TOPIC)
        except Exception:
            logger.exception("[통화 종료] 앱에 종료 신호를 보내지 못함")
            raise


# 최대 통화 시간이 지나면 AI가 한마디로 마무리하게 하고 끊는다. 마무리 말이 늦어져도 20초 뒤에는 끊는다.
async def end_at_time_limit(session, agent):
    await asyncio.sleep(MAX_CALL_SECONDS)
    logger.info("최대 통화 시간 %d분이 지나 통화를 마무리합니다", MAX_CALL_SECONDS // 60)
    try:
        session.interrupt()
        await asyncio.wait_for(session.generate_reply(instructions=TIME_LIMIT_INSTRUCTIONS).wait_for_playout(), 20)
    except Exception:
        logger.exception("최대 통화 시간 마무리 말을 끝까지 재생하지 못했습니다")
    finally:
        await agent.hang_up("최대 통화 시간")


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
    agent = ScenarioAgent(scenario)
    hang_up_tasks = set()

    # AI(assistant)의 말만 본다. 이 이벤트는 AI 말이 다 재생된 뒤에 오고, 사용자에게 끊긴 말은 제외한다.
    def hang_up_after_farewell(event):
        item = event.item
        if getattr(item, "role", None) != "assistant":
            return
        farewell = is_farewell(item.text_content or "")
        # 디버깅: AI 말마다 작별 인사로 봤는지. "끊김=True"면 작별 인사여도 끊지 않는다.
        logger.info("[통화 종료] AI 말 판단: 작별=%s 끊김=%s 끝부분=\"%s\"", farewell, item.interrupted,
                    (item.text_content or "")[-40:])
        if item.interrupted or not farewell:
            return
        task = asyncio.create_task(agent.hang_up("작별 인사"))
        hang_up_tasks.add(task)
        task.add_done_callback(hang_up_tasks.discard)

    session.on("conversation_item_added", hang_up_after_farewell)

    # Gemini가 end_call(EndCallTool)을 불러 마무리 말을 마치면 세션이 닫힌다. 앱이 끊어서 닫힌 경우(finish.json 있음)는 넘어간다.
    async def hang_up_on_close():
        if not await connection.ended():
            await agent.hang_up("AI 판단")

    def on_session_close(_event):
        task = asyncio.create_task(hang_up_on_close())
        hang_up_tasks.add(task)
        task.add_done_callback(hang_up_tasks.discard)

    session.on("close", on_session_close)
    await session.start(room=ctx.room, agent=agent)
    time_limit = asyncio.create_task(end_at_time_limit(session, agent))
    logger.info("[통화 종료] 최대 통화 시간 타이머 시작 (%d분 뒤 마무리)", MAX_CALL_SECONDS // 60)

    async def stop_time_limit():
        time_limit.cancel()

    ctx.add_shutdown_callback(stop_time_limit)


if __name__ == "__main__":
    agents.cli.run_app(server)
