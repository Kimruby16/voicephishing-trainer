import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from livekit.agents.voice.speech_handle import SpeechHandle
from livekit.plugins.google.realtime import RealtimeModel

from agent import DefaultAgent, UserDataTask, _send_dc_summary


async def test_default_scenario_edit_tool_allows_partial_updates():
    scenario = Path(__file__).resolve().parents[2] / "backend/scenarios/default.json"
    cfg = json.loads(scenario.read_text(encoding="utf-8"))
    task = UserDataTask(cfg["prompts"]["default_agent"]["agent_instructions"], cfg)
    edit_tool = next(tool for tool in task.tools if tool.id == "edit_user_data_list")

    assert not edit_tool.info.raw_schema["parameters"].get("required")


async def test_survey_ends_after_goodbye_without_waiting_for_tool_reply(monkeypatch):
    config = Path(__file__).resolve().parents[1] / "config.json"
    agent = DefaultAgent(config.read_text(encoding="utf-8"))
    goodbye = SpeechHandle.create()
    session = Mock()
    session.generate_reply.return_value = goodbye
    session.current_agent._get_activity_or_raise.return_value = SimpleNamespace(
        llm=Mock(spec=RealtimeModel),
        realtime_llm_session=SimpleNamespace(
            capabilities=SimpleNamespace(auto_tool_reply_generation=True),
        ),
    )
    job = Mock(proc=SimpleNamespace(userdata={}))
    job.make_session_report.side_effect = RuntimeError("RecorderIO is still recording")
    monkeypatch.setattr(DefaultAgent, "session", session)
    monkeypatch.setattr("agent.get_job_context", lambda: job)

    finish = asyncio.create_task(agent._finish_data_collection({"user_data": []}))
    await asyncio.sleep(0)
    session.generate_reply.assert_called_once()
    session.shutdown.assert_not_called()

    goodbye._mark_done()
    await finish
    await asyncio.sleep(0)

    session.shutdown.assert_called_once_with()
    job.make_session_report.assert_not_called()
    assert [call.args[0] for call in session.once.call_args_list] == ["close"]


async def test_room_is_deleted_at_session_end_only_when_agent_ended_call():
    ctx = Mock(proc=SimpleNamespace(userdata={"dc_results": None}))
    ctx.delete_room = AsyncMock()
    ctx.make_session_report.return_value = Mock(started_at=None)

    await _send_dc_summary(ctx)  # trainee hung up before the goodbye
    ctx.delete_room.assert_not_awaited()

    ctx.proc.userdata["dc_results"] = {"user_data": []}
    await _send_dc_summary(ctx)
    ctx.delete_room.assert_awaited_once_with()


# Agent behavior is covered by the simulations in scenarios.yaml, which run full
# conversations against the agent on LiveKit Cloud (see README.md). The eval
# below is kept as an example of the in-process testing framework
# (https://docs.livekit.io/agents/start/testing/) for turn-level checks that
# don't need a live session. Uncomment it and run `uv run pytest` to use it.
#
# import textwrap
#
# import pytest
# from livekit.agents import AgentSession, inference, llm
#
# from agent import Assistant
#
#
# def _judge_llm() -> llm.LLM:
#     return inference.LLM(model="openai/gpt-4.1-mini")
#
#
# @pytest.mark.asyncio
# async def test_offers_assistance() -> None:
#     """Evaluation of the agent's friendly nature."""
#     async with (
#         _judge_llm() as judge_llm,
#         AgentSession() as session,
#     ):
#         await session.start(Assistant())
#
#         # Run an agent turn following the user's greeting
#         result = await session.run(user_input="Hello")
#
#         # Evaluate the agent's response for friendliness
#         await (
#             result.expect.next_event()
#             .is_message(role="assistant")
#             .judge(
#                 judge_llm,
#                 intent=textwrap.dedent(
#                     """\
#                     Greets the user in a friendly manner.
#
#                     Optional context that may or may not be included:
#                     - Offer of assistance with any request the user may have
#                     - Other small talk or chit chat is acceptable, so long as it is friendly and not too intrusive
#                     """
#                 ),
#             )
#         )
#
#         # Ensures there are no function calls or other unexpected events
#         result.expect.no_more_events()
