"""LiveKit participant backed by Gemini Live input and output transcription."""
import json
import os
from uuid import UUID

from dotenv import load_dotenv
from google.genai import types
from livekit import agents
from livekit.agents import Agent, AgentServer, AgentSession
from livekit.plugins import google, silero

from record_store import RecordStore
from settings import BACKEND, Settings
from training_capture import TrainingCapture

load_dotenv(BACKEND / ".env")

def prewarm(proc: agents.JobProcess):
    proc.userdata["vad"] = silero.VAD.load(force_cpu=True)


server = AgentServer(setup_fnc=prewarm, shutdown_process_timeout=20)


@server.rtc_session(agent_name=os.getenv("LIVEKIT_AGENT_NAME", "voicephishing-trainer"))
async def training_call(ctx: agents.JobContext):
    metadata = json.loads(ctx.job.metadata or "{}")
    if metadata.get("scenarioId") != "scenario-prosecutor-01":
        raise ValueError("Unsupported scenario")
    training_id = str(UUID(metadata["trainingId"]))
    settings = Settings.from_env()
    directory = RecordStore(settings).directory(training_id)
    await ctx.connect(auto_subscribe=agents.AutoSubscribe.AUDIO_ONLY)
    participant = await ctx.wait_for_participant()
    # This local model only detects speech boundaries. Gemini performs all STT.
    detector = ctx.proc.userdata["vad"]
    capture = TrainingCapture(directory, ctx.room, participant, detector)
    options = {"voice": "Puck", "input_audio_transcription": types.AudioTranscriptionConfig(),
               "output_audio_transcription": types.AudioTranscriptionConfig()}
    if os.getenv("GEMINI_LIVE_MODEL"):
        options["model"] = os.environ["GEMINI_LIVE_MODEL"]
    session = AgentSession(llm=google.realtime.RealtimeModel(**options), session_close_transcript_timeout=2)
    capture.attach_session(session)

    async def save_capture():
        await capture.finish(session)

    ctx.add_shutdown_callback(save_capture)
    await session.start(room=ctx.room, agent=Agent(instructions=""))


if __name__ == "__main__":
    agents.cli.run_app(server)
