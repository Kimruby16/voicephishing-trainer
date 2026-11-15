"""Korean practice caller. Run from backend: python agent.py dev"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from livekit import agents
from livekit.agents import Agent, AgentServer, AgentSession
from livekit.plugins import google
from training_capture import TrainingCapture

load_dotenv(Path(__file__).with_name(".env"))

INSTRUCTIONS = """
당신은 보이스피싱 예방 앱의 한국어 모의 전화 상대입니다. 실제 기관이 아닙니다.
첫 인사에 반드시 '보이스피싱 예방을 위한 모의 훈련 전화입니다'라고 알리세요.
이후 가상의 수사기관 직원을 연기하되 사용자의 답을 듣고 짧게 대화하세요.
훈련에서 익힐 네 가지 의심 신호를 순서대로 예시로 들려주세요:
1. '고객님 명의 계좌가 범죄에 연루되어 확인 전화드렸습니다.'
2. '담당 검사님께 바로 연결해 드리겠습니다.'
3. '수사 중인 사건이라 가족에게도 알리시면 안 됩니다.'
4. '자산을 보호하려면 안전계좌로 옮겨 두셔야 합니다.'
실제 이름, 주민번호, 계좌번호, 비밀번호, 인증번호, 송금, 앱 설치를 요구하지 마세요.
실제 계좌번호, URL, 연락처를 만들거나 제공하지 마세요.
사용자가 의심하거나 그만하고 싶어 하면 연기를 멈추고 전화를 끊어 확인하는 대응을 안내하세요.
훈련용 예시임을 물으면 즉시 사실대로 답하세요. 한국어로만 말하세요.
"""

server = AgentServer()


@server.rtc_session(agent_name=os.getenv("LIVEKIT_AGENT_NAME", "voicephishing-trainer"))
async def training_call(ctx: agents.JobContext):
    metadata = json.loads(ctx.job.metadata or "{}")
    if metadata.get("scenarioId") != "scenario-prosecutor-01":
        raise ValueError("Unsupported training scenario")

    options = {"voice": "Puck"}
    if os.getenv("GEMINI_LIVE_MODEL"):
        options["model"] = os.environ["GEMINI_LIVE_MODEL"]
    session = AgentSession(llm=google.realtime.RealtimeModel(**options))
    await ctx.connect(auto_subscribe=agents.AutoSubscribe.AUDIO_ONLY)
    participant = await ctx.wait_for_participant()
    capture = TrainingCapture(metadata["trainingId"], ctx.room, participant)
    capture.attach_session(session)
    async def save_capture():
        await capture.finish(session)
    ctx.add_shutdown_callback(save_capture)
    await session.start(room=ctx.room, agent=Agent(instructions=INSTRUCTIONS))
    await session.generate_reply(
        instructions="모의 훈련 전화임을 밝히고 인사한 뒤 첫 번째 계좌 범죄 연루 예시로 대화를 시작하세요."
    )


if __name__ == "__main__":
    agents.cli.run_app(server)
