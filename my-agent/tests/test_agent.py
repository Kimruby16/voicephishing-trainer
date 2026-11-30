import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from livekit.agents.voice.run_result import RunResult
from livekit.agents.voice.speech_handle import SpeechHandle
from livekit.plugins.google.realtime import RealtimeModel
from livekit.protocol import agent_simulation as sim_pb

from agent import (
    _TEXT_SIM_DELETE_ROOM_DELAY_SECONDS,
    _TEXT_SIM_GOODBYE_FLUSH_SECONDS,
    DefaultAgent,
    UserDataTask,
    _resolve_metadata,
    _send_dc_summary,
    _validate_agent_config,
)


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


def _make_sim_ctx(userdata, mode=sim_pb.SimulationMode.SIMULATION_MODE_TEXT):
    sim = Mock()
    sim.userdata.return_value = userdata
    sim.simulation_mode = mode
    sim.simulation_run_id = "SR_test"
    sim.simulation_job_id = "SRJ_test"
    ctx = Mock()
    ctx.job.metadata = ""
    ctx.simulation_context.return_value = sim
    ctx.is_fake_job.return_value = False
    return ctx


def test_resolve_metadata_reads_simulation_agent_config(scenario_config):
    ctx = _make_sim_ctx({"agent_config": scenario_config})

    metadata, is_sim, is_text = _resolve_metadata(ctx)

    assert is_sim is True
    assert is_text is True
    parsed = json.loads(metadata)
    assert parsed["prompts"] == scenario_config["prompts"]
    assert parsed["structured_output"] == scenario_config["structured_output"]
    agent = DefaultAgent(metadata)
    assert (
        agent._agent_instructions
        == scenario_config["prompts"]["default_agent"]["agent_instructions"]
    )


@pytest.mark.parametrize(
    "userdata",
    [
        {},
        {"training_scenario_id": "scn-1"},
        {"agent_config": None},
        {"agent_config": ""},
        {"agent_config": "{invalid"},
        {"agent_config": {"prompts": {}}},
        {
            "agent_config": {
                "prompts": {
                    "default_agent": {},
                    "user_data_task": {},
                    "finish_data_collection": {},
                },
                "structured_output": {"fields": []},
            }
        },
    ],
)
def test_resolve_metadata_raises_preparation_error_when_agent_config_missing_or_invalid(
    userdata,
):
    ctx = _make_sim_ctx(userdata)

    with pytest.raises(ValueError):
        _resolve_metadata(ctx)


def test_resolve_metadata_keeps_production_metadata_unchanged(scenario_config):
    raw = json.dumps(scenario_config, ensure_ascii=False)
    ctx = Mock()
    ctx.job.metadata = raw

    metadata, is_sim, is_text = _resolve_metadata(ctx)

    assert metadata == raw
    assert is_sim is False
    assert is_text is False


def test_validate_agent_config_rejects_bad_field_type(scenario_config):
    bad = json.loads(json.dumps(scenario_config))
    bad["structured_output"]["fields"][0]["type"] = "array"

    with pytest.raises(ValueError, match=r"structured_output\.fields"):
        _validate_agent_config(bad)


async def test_send_dc_summary_logs_simulation_tool_summary(caplog):
    sim = Mock(simulation_run_id="SR_1", simulation_job_id="SRJ_1")
    ctx = Mock(
        proc=SimpleNamespace(
            userdata={
                "dc_results": None,
                "tool_calls": [
                    {
                        "name": "edit_user_data_list",
                        "arguments": {"PDA-003": "1980.01.01"},
                    }
                ],
            }
        ),
        room=SimpleNamespace(name="sim-room-1"),
    )
    ctx.simulation_context.return_value = sim
    ctx.delete_room = AsyncMock()

    with caplog.at_level("INFO"):
        await _send_dc_summary(ctx)

    assert "SIMULATION_TOOL_SUMMARY" in caplog.text
    assert "SRJ_1" in caplog.text
    assert "PDA-003" in caplog.text
    ctx.delete_room.assert_not_awaited()


async def test_text_sim_agent_starts_with_say_and_skips_task_on_enter_reply(
    scenario_config, monkeypatch
):
    agent = DefaultAgent(scenario_config, is_text_sim=True)
    session = Mock()
    greeting_handle = SpeechHandle.create()
    greeting_handle._mark_done()
    session.say.return_value = greeting_handle
    session.generate_reply = Mock()
    monkeypatch.setattr(DefaultAgent, "session", session)

    captured_tasks: list[UserDataTask] = []

    class FakeTaskGroup:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def add(self, factory, **kwargs):
            captured_tasks.append(factory())

        def __await__(self):
            async def _run():
                return SimpleNamespace(task_results={"user_data": []})

            return _run().__await__()

    monkeypatch.setattr("agent.TaskGroup", FakeTaskGroup)
    finish_mock = AsyncMock()
    monkeypatch.setattr(agent, "_finish_data_collection", finish_mock)

    await agent.on_enter()

    session.say.assert_called_once_with(
        scenario_config["prompts"]["default_agent"]["greeting_instructions"],
        allow_interruptions=True,
        add_to_chat_ctx=True,
    )
    session.generate_reply.assert_not_called()
    assert len(captured_tasks) == 1
    assert captured_tasks[0]._is_text_sim is True

    # UserDataTask.on_enter must not emit a second opening reply in text simulations.
    monkeypatch.setattr(UserDataTask, "session", session)
    await captured_tasks[0].on_enter()
    session.generate_reply.assert_not_called()
    finish_mock.assert_awaited_once_with({"user_data": []})


async def test_text_sim_finish_data_collection_uses_say_for_goodbye(
    scenario_config, monkeypatch
):
    agent = DefaultAgent(scenario_config, is_text_sim=True)
    goodbye = SpeechHandle.create()
    session = Mock()
    session.say.return_value = goodbye
    session.generate_reply = Mock()
    session.current_agent._get_activity_or_raise.return_value = SimpleNamespace(
        llm=Mock(spec=RealtimeModel),
        realtime_llm_session=SimpleNamespace(
            capabilities=SimpleNamespace(auto_tool_reply_generation=True),
        ),
    )
    job = Mock(proc=SimpleNamespace(userdata={}))
    sleeps: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float):
        sleeps.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(DefaultAgent, "session", session)
    monkeypatch.setattr("agent.get_job_context", lambda: job)
    monkeypatch.setattr("agent.asyncio.sleep", fake_sleep)

    finish = asyncio.create_task(agent._finish_data_collection({"user_data": []}))
    await real_sleep(0)
    fdc = agent._p["finish_data_collection"]
    session.say.assert_called_once_with(
        fdc["end_instructions"],
        add_to_chat_ctx=True,
    )
    session.generate_reply.assert_not_called()

    goodbye._mark_done()
    await finish
    await real_sleep(0)
    assert sleeps == [_TEXT_SIM_GOODBYE_FLUSH_SECONDS]
    session.shutdown.assert_called_once_with()


async def test_text_sim_send_dc_summary_delays_room_deletion(monkeypatch):
    events: list[str] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float):
        events.append(f"sleep:{delay}")
        await real_sleep(0)

    async def fake_delete_room():
        events.append("delete_room")

    sim = SimpleNamespace(
        simulation_mode=sim_pb.SimulationMode.SIMULATION_MODE_TEXT,
        simulation_run_id="SR_test123",
        simulation_job_id="SRJ_test123",
    )
    ctx = Mock()
    ctx.proc = SimpleNamespace(
        userdata={"dc_results": {"user_data": []}, "tool_calls": []}
    )
    ctx.room = SimpleNamespace(name="sim-test-room")
    ctx.simulation_context.return_value = sim
    ctx.delete_room = AsyncMock(side_effect=fake_delete_room)
    ctx.make_session_report.return_value = SimpleNamespace(
        job_id="AJ_1", room_id="RM_1", room="sim-test-room", started_at=None
    )

    monkeypatch.setattr("agent.asyncio.sleep", fake_sleep)
    await _send_dc_summary(ctx)

    assert events == [
        f"sleep:{_TEXT_SIM_DELETE_ROOM_DELAY_SECONDS}",
        "delete_room",
    ]


async def test_text_sim_holds_run_result_until_goodbye_speech_finishes(
    scenario_config, monkeypatch
):
    agent = DefaultAgent(scenario_config, is_text_sim=True)
    task = UserDataTask(
        agent._agent_instructions,
        scenario_config,
        is_text_sim=True,
        on_text_sim_complete=agent._hold_text_sim_run_state,
    )
    complete = Mock()
    monkeypatch.setattr(task, "complete", complete)
    monkeypatch.setattr(task, "done", lambda: complete.called)

    run_result: RunResult[None] = RunResult(output_type=None)
    tool_speech = SpeechHandle.create()
    run_result._watch_handle(tool_speech)

    goodbye = SpeechHandle.create()

    def fake_say(_text, *, add_to_chat_ctx=True):
        assert add_to_chat_ctx is True
        # RunResult must still be open when session.say() runs so it watches goodbye.
        assert not run_result.done()
        run_result._watch_handle(goodbye)
        return goodbye

    session = Mock()
    session._global_run_state = run_result
    session.say.side_effect = fake_say
    session.current_agent._get_activity_or_raise.return_value = SimpleNamespace(
        llm=Mock(spec=RealtimeModel),
        realtime_llm_session=SimpleNamespace(
            capabilities=SimpleNamespace(auto_tool_reply_generation=True),
        ),
    )
    job = Mock(proc=SimpleNamespace(userdata={}))
    monkeypatch.setattr(DefaultAgent, "session", session)
    monkeypatch.setattr("agent.get_job_context", lambda: job)
    monkeypatch.setattr("agent.asyncio.sleep", AsyncMock())

    # Tool completes and its speech handle finishes BEFORE _finish_data_collection runs.
    await task.record_user_data(SimpleNamespace(session=session))
    tool_speech._mark_done()
    await asyncio.sleep(0)

    # Without the handoff hold, RunResult would already be done with zero assistant text.
    assert not run_result.done()

    finish = asyncio.create_task(agent._finish_data_collection({"user_data": []}))
    await asyncio.sleep(0)
    assert not run_result.done()

    goodbye._mark_done()
    await finish
    await asyncio.sleep(0)

    assert run_result.done()
    session.shutdown.assert_called_once_with()


async def test_record_user_data_is_idempotent_when_task_already_done(
    user_data_task, monkeypatch
):
    complete = Mock()
    monkeypatch.setattr(user_data_task, "complete", complete)
    monkeypatch.setattr(user_data_task, "done", lambda: complete.called)

    await user_data_task.record_user_data(Mock())
    await user_data_task.record_user_data(Mock())

    complete.assert_called_once_with([])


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
