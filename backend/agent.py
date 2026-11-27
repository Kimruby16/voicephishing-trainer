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
from livekit.agents import Agent, AgentServer, AgentSession, CloseReason
from livekit.agents.beta.tools import EndCallTool
from livekit.plugins import silero

from gemini_recovery import RecoveringRealtimeModel
from live_connection import LiveConnectionControl
from record_store import RecordStore
from scenario_store import ScenarioStore, agent_instructions, greeting_instructions
from settings import BACKEND, OWN_AGENT_NAME, Settings
from training_capture import TrainingCapture

load_dotenv(BACKEND / ".env")
logger = logging.getLogger("voicephishing.agent")


MAX_CALL_SECONDS = 7 * 60
GOODBYE_TIMEOUT_SECONDS = 20
CALL_END_TOPIC = "call-end"

# Gemini가 작별 인사만 하고 end_call을 빠뜨릴 때가 있어서, AI 말의 마지막 문장이 작별 인사면 agent가 직접 끊는다.
FAREWELLS = ("통화 감사합니다", "연락드리겠습니다", "연락 드리겠습니다", "수고하십시오", "수고하세요", "들어가세요",
             "안녕히", "끊겠습니다", "좋은 하루", "통화를 마치겠습니다", "이만 마치겠습니다")


# 마지막 문장이 작별 표현이거나, 감사 인사로 끝나고 질문이 없으면 작별 인사로 본다.
# ("확인 감사합니다. 그럼 계좌번호를 알려주시겠어요?"처럼 질문이 이어지면 계속 통화한다)
def is_farewell(text):
    sentences = [sentence.strip() for sentence in re.split(r"[.!?]", text) if sentence.strip()]
    if not sentences:
        return False
    last = sentences[-1]
    thanks = last.endswith(("감사합니다", "고맙습니다")) and "?" not in text
    return thanks or any(word in last for word in FAREWELLS)


TIME_LIMIT_INSTRUCTIONS = "통화를 마칠 시간입니다. 질문하지 말고 한두 문장으로 자연스럽게 통화를 마무리하세요."
END_CALL_DESCRIPTION = "훈련 대화가 마무리됐거나 상대가 통화를 끝내겠다고 분명히 말하면 이 도구를 호출하세요."


# 생성된 시나리오의 end_call_tool 설정으로 LiveKit EndCallTool을 만든다. 설정이 없으면 LiveKit 기본값을 쓴다.
# 방을 지우면 앱이 종료 신호를 못 받고 바로 끊기므로 delete_room=False. 첫인사 중에는 끊지 못하게 한다.
def end_call_tool(scenario, on_tool_called):
    config = scenario["prompts"]["default_agent"].get("end_call_tool", {})
    description = config.get("extra_description") or ""
    return EndCallTool(
        extra_description=f"{END_CALL_DESCRIPTION}\n{description}".strip(),
        end_instructions=config.get("end_instructions", "say goodbye to the user"),
        delete_room=False, ignore_on_enter=True, on_tool_called=on_tool_called,
    )


# 시나리오 instruction대로 역할을 하고, 연결되면 먼저 첫마디를 한다.
class ScenarioAgent(Agent):
    def __init__(self, scenario, on_end_tool_called):
        super().__init__(instructions=agent_instructions(scenario), tools=[end_call_tool(scenario, on_end_tool_called)])
        self.greeting = greeting_instructions(scenario)

    async def on_enter(self):
        logger.info("첫마디 요청: %s", self.greeting.splitlines()[0])
        self.session.generate_reply(instructions=self.greeting)

# 최대 통화 시간이 지나면 AI가 한마디로 마무리하게 하고 끊는다. 마무리 말이 늦어져도 20초 뒤에는 끊는다.
async def end_at_time_limit(session, request_end):
    await asyncio.sleep(MAX_CALL_SECONDS)
    logger.info("최대 통화 시간 %d분이 지나 통화를 마무리합니다", MAX_CALL_SECONDS // 60)
    try:
        session.interrupt()
        reply = session.generate_reply(instructions=TIME_LIMIT_INSTRUCTIONS)
        await asyncio.wait_for(reply.wait_for_playout(), GOODBYE_TIMEOUT_SECONDS)
    except Exception:
        logger.exception("최대 통화 시간 마무리 말을 끝까지 재생하지 못했습니다")
    request_end("최대 통화 시간")


def prewarm(proc: agents.JobProcess):
    proc.userdata["vad"] = silero.VAD.load(force_cpu=True)


server = AgentServer(setup_fnc=prewarm, shutdown_process_timeout=20)


@server.rtc_session(agent_name=OWN_AGENT_NAME)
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
    session = AgentSession(llm=RecoveringRealtimeModel(connection, api_key=settings.gemini_api_key, **options),
                           session_close_transcript_timeout=2)
    capture.attach_session(session)
    # 디버깅: Gemini가 내 말을 말로 알아듣는지. "말 시작"만 있고 "끝"이 없으면 소음 등으로 말이 끝난 걸 판단 못 한 것.
    session.on("user_state_changed", lambda event: logger.info(
        "Gemini 판단 - 사용자: %s → %s", event.old_state, event.new_state))
    session.on("agent_state_changed", lambda event: logger.info(
        "Gemini 판단 - AI: %s → %s", event.old_state, event.new_state))
    session.on("user_input_transcribed", lambda event: logger.info(
        "Gemini 받아쓰기(%s): \"%s\"", "최종" if event.is_final else "중간", event.transcript))

    end_task = None
    tool_deadline = None
    time_limit = None

    async def complete_call(reason):
        if await connection.ended():
            return
        # Drain the session and persist the final turns before the client leaves the room.
        try:
            await capture.finish(session)
        except OSError:
            logger.exception("[통화 종료] 마지막 통화 기록을 저장하지 못했습니다")
        # 상태를 먼저 저장해 두면 LiveKit 데이터 메시지를 놓친 앱도 /connection에서 확인할 수 있다.
        try:
            if not await connection.complete():
                return
        except OSError:
            logger.exception("[통화 종료] AI 종료 상태를 저장하지 못했습니다")
        logger.info("[통화 종료] AI가 통화를 마무리함 (%s)", reason)
        try:
            await asyncio.wait_for(ctx.room.local_participant.publish_data(
                b"end", reliable=True, topic=CALL_END_TOPIC), timeout=2)
        except Exception:
            logger.exception("[통화 종료] 앱에 종료 신호를 보내지 못했습니다")
        finally:
            ctx.shutdown(reason="training_completed")

    def request_end(reason):
        nonlocal end_task
        if end_task is None:
            end_task = asyncio.create_task(complete_call(reason))

    async def end_if_tool_stalls():
        await asyncio.sleep(GOODBYE_TIMEOUT_SECONDS)
        request_end("AI 종료 도구 시간 초과")

    async def on_end_tool_called(_event):
        nonlocal tool_deadline
        if tool_deadline is None:
            tool_deadline = asyncio.create_task(end_if_tool_stalls())

    async def save_capture():
        for task in (time_limit, tool_deadline):
            if task is not None:
                task.cancel()
        try:
            if end_task is not None:
                await end_task
        finally:
            try:
                await connection.close()
            finally:
                await capture.finish(session)

    ctx.add_shutdown_callback(save_capture)
    agent = ScenarioAgent(scenario, on_end_tool_called)

    # AI(assistant)의 말만 본다. 이 이벤트는 AI 말이 다 재생된 뒤에 오고, 사용자에게 끊긴 말은 제외한다.
    def hang_up_after_farewell(event):
        item = event.item
        if getattr(item, "role", None) != "assistant":
            return
        farewell = is_farewell(item.text_content or "")
        # 디버깅: AI 말마다 작별 인사로 봤는지. "끊김=True"면 작별 인사여도 끊지 않는다.
        logger.info("[통화 종료] AI 말 판단: 작별=%s 끊김=%s 끝부분=\"%s\"", farewell, item.interrupted,
                    (item.text_content or "")[-40:])
        if farewell and not item.interrupted:
            request_end("작별 인사")

    session.on("conversation_item_added", hang_up_after_farewell)

    def on_session_close(event):
        if connection.stopped.is_set():
            return
        if tool_deadline is not None and event.reason == CloseReason.USER_INITIATED:
            request_end("AI 판단")
        elif end_task is None:
            ctx.shutdown(reason=event.reason.value)

    session.on("close", on_session_close)
    await session.start(room=ctx.room, agent=agent)
    capture.attach_caller_playout(session.output.audio)
    time_limit = asyncio.create_task(end_at_time_limit(session, request_end))
    logger.info("[통화 종료] 최대 통화 시간 타이머 시작 (%d분 뒤 마무리)", MAX_CALL_SECONDS // 60)


if __name__ == "__main__":
    agents.cli.run_app(server)
