import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from livekit.agents.voice.speech_handle import SpeechHandle
from livekit.plugins.google.realtime import RealtimeModel

from agent import DefaultAgent, UserDataTask, _send_dc_summary


@pytest.fixture
def scenario_config():
    scenario = Path(__file__).resolve().parents[2] / "backend/scenarios/default.json"
    return json.loads(scenario.read_text(encoding="utf-8"))


@pytest_asyncio.fixture
async def user_data_task(scenario_config):
    instructions = scenario_config["prompts"]["default_agent"]["agent_instructions"]
    return UserDataTask(instructions, scenario_config)


async def test_default_scenario_edit_tool_allows_partial_updates(user_data_task):
    edit_tool = next(
        tool for tool in user_data_task.tools if tool.id == "edit_user_data_list"
    )

    assert not edit_tool.info.raw_schema["parameters"].get("required")


async def test_edit_tool_publishes_merged_attributes(scenario_config, monkeypatch):
    fields = scenario_config["structured_output"]["fields"]
    fields.append({**fields[0], "name": "lk.agent.state"})
    instructions = scenario_config["prompts"]["default_agent"]["agent_instructions"]
    user_data_task = UserDataTask(instructions, scenario_config)
    job = Mock()
    set_attributes = job.room.local_participant.set_attributes = AsyncMock()
    monkeypatch.setattr("agent.get_job_context", lambda: job)

    await user_data_task._edit_user_data_list(
        Mock(),
        {"PDA-007": "  첫 값\t", "PDA-010": 0, "PDA-013": "", "lk.agent.state": "무시"},
    )
    set_attributes.assert_awaited_once_with({"PDA-007": "첫 값", "PDA-010": "0"})

    await user_data_task._edit_user_data_list(
        Mock(), {"PDA-007": " \t\n", "PDA-010": False, "PDA-013": {"nested": "무시"}}
    )
    set_attributes.assert_awaited_with({"PDA-007": "첫 값", "PDA-010": "0"})

    monkeypatch.setattr(user_data_task, "complete", Mock())
    await user_data_task._edit_user_data_list(
        Mock(),
        {
            "PDA-007": "최신 값",
            "PDA-010": None,
            "PDA-013": "가" * 65537,
            "lk.fake": "무시",
        },
    )
    assert set_attributes.await_count == 3
    set_attributes.assert_awaited_with(
        {"PDA-007": "최신 값", "PDA-010": "0", "PDA-013": "가" * 200}
    )


@pytest.mark.parametrize("blank", ["", " \t"])
async def test_edit_tool_completes_once_when_all_fields_have_values(
    user_data_task, monkeypatch, blank
):
    monkeypatch.setattr(user_data_task, "_publish_user_data", AsyncMock())
    complete = Mock()
    monkeypatch.setattr(user_data_task, "complete", complete)
    monkeypatch.setattr(user_data_task, "done", lambda: complete.called)
    context = Mock()
    incomplete = {"PDA-007": "모의 응답", "PDA-010": blank, "PDA-013": "모의 응답 3"}
    remaining = {"PDA-010": "모의 응답 2"}

    result = await user_data_task._edit_user_data_list(context, incomplete)

    assert result == user_data_task._p["edit_user_data_list_tool_response"].replace(
        "{count}", "1"
    )
    complete.assert_not_called()

    assert await user_data_task._edit_user_data_list(context, remaining) is None
    complete.assert_called_once_with([incomplete, remaining])

    assert await user_data_task._edit_user_data_list(context, remaining) is None
    complete.assert_called_once_with([incomplete, remaining])


async def test_survey_edit_tool_returns_template_without_completing(monkeypatch):
    config = Path(__file__).resolve().parents[1] / "config.json"
    survey = json.loads(config.read_text(encoding="utf-8"))
    task = UserDataTask(
        survey["prompts"]["default_agent"]["agent_instructions"], survey
    )
    complete = Mock()
    monkeypatch.setattr(task, "complete", complete)
    monkeypatch.setattr(task, "_publish_user_data", AsyncMock())

    result = await task._edit_user_data_list(
        Mock(), {"question": "서비스는 어땠나요?", "answer": "사용하기 쉬웠어요."}
    )

    assert result == task._p["edit_user_data_list_tool_response"].replace(
        "{count}", "1"
    )
    complete.assert_not_called()


async def test_concurrent_edits_share_timeout_window(
    user_data_task, monkeypatch, caplog
):
    async def stalled_publish(_attributes):
        await asyncio.Event().wait()

    job = Mock()
    set_attributes = job.room.local_participant.set_attributes = AsyncMock(
        side_effect=stalled_publish
    )
    monkeypatch.setattr("agent.get_job_context", lambda: job)

    responses = await asyncio.wait_for(
        asyncio.gather(
            user_data_task._edit_user_data_list(Mock(), {"PDA-007": "첫 값"}),
            user_data_task._edit_user_data_list(Mock(), {"PDA-007": "최신 값"}),
        ),
        timeout=3,
    )

    template = user_data_task._p["edit_user_data_list_tool_response"]
    assert responses == [template.replace("{count}", count) for count in ("1", "2")]
    assert set_attributes.await_count >= 1
    assert (
        caplog.text.count(
            "Could not publish collected user data as participant attributes"
        )
        == 2
    )


async def test_edit_tool_returns_normally_without_job_context(
    user_data_task, monkeypatch
):
    monkeypatch.setattr("agent.get_job_context", Mock(side_effect=RuntimeError))

    result = await user_data_task._edit_user_data_list(Mock(), {"PDA-006": "수원시"})

    assert result == user_data_task._p["edit_user_data_list_tool_response"].replace(
        "{count}", "1"
    )


@pytest.mark.parametrize(
    "config_path", ["my-agent/config.json", "backend/scenarios/default.json"]
)
async def test_call_ends_after_goodbye_without_waiting_for_tool_reply(
    monkeypatch, config_path
):
    config = Path(__file__).resolve().parents[2] / config_path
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
    fdc = agent._p["finish_data_collection"]
    session.generate_reply.assert_called_once_with(
        instructions=fdc["goodbye_prompt_template"].replace(
            "{end_instructions}", fdc["end_instructions"]
        ),
        tool_choice="none",
    )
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
