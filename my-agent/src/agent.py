import asyncio
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    AgentTask,
    AudioConfig,
    BackgroundAudioPlayer,
    BuiltinAudioClip,
    JobContext,
    RunContext,
    ToolError,
    cli,
    function_tool,
    get_job_context,
    llm,
    room_io,
    utils,
)
from livekit.agents.beta.tools import EndCallTool
from livekit.agents.beta.workflows import TaskGroup
from livekit.agents.llm.chat_context import FunctionCall
from livekit.agents.llm.utils import execute_function_call
from livekit.agents.voice.run_result import RunResult
from livekit.plugins import ai_coustics, google

logger = logging.getLogger("agent-assistant-capstone-2026")

load_dotenv(".env.local")


def _to_json_serializable(obj):
    """Convert dataclasses and nested structures to JSON-serializable form."""
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, list):
        return [_to_json_serializable(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _to_json_serializable(v) for k, v in obj.items()}
    return obj


_JSON_TYPES = {"str": "string", "int": "integer", "float": "number", "bool": "boolean"}
# In LiveKit text simulations, session.say() finishes in ~5ms (no TTS audio playback)
# and queues the closing lk.transcription stream asynchronously on the WebRTC data channel.
# Deleting the room milliseconds later drops the closing packet mid-flight and makes
# LiveKit's simulator abort with END_REASON_EMPTY_RESPONSE.
_TEXT_SIM_GOODBYE_FLUSH_SECONDS = 0.5
_TEXT_SIM_DELETE_ROOM_DELAY_SECONDS = 2.5


def _is_text_simulation(sim) -> bool:
    if sim is None:
        return False
    from livekit.protocol import agent_simulation as sim_pb

    return getattr(sim, "simulation_mode", None) == sim_pb.SimulationMode.SIMULATION_MODE_TEXT


def _load_config(jsonstring) -> dict:
    if isinstance(jsonstring, dict):
        return jsonstring
    return json.loads(
        jsonstring
        # Path(__file__).with_name("prompt.json").read_text(encoding="utf-8")
    )


def _validate_agent_config(raw) -> str:
    """Validate and serialize agent_config passed via simulation userdata or file."""
    if raw is None:
        raise ValueError("simulation userdata.agent_config is missing")
    if isinstance(raw, str):
        if not raw.strip():
            raise ValueError("simulation userdata.agent_config is empty")
        try:
            cfg = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError(
                "simulation userdata.agent_config is invalid JSON"
            ) from error
    elif isinstance(raw, dict):
        cfg = raw
    else:
        raise ValueError(
            "simulation userdata.agent_config must be an object or JSON string"
        )

    if not isinstance(cfg, dict):
        raise ValueError("simulation userdata.agent_config must be a JSON object")

    prompts = cfg.get("prompts")
    if not isinstance(prompts, dict):
        raise ValueError("agent_config.prompts is missing or invalid")
    for section in ("default_agent", "user_data_task", "finish_data_collection"):
        if not isinstance(prompts.get(section), dict):
            raise ValueError(f"agent_config.prompts.{section} is missing or invalid")

    default_agent = prompts["default_agent"]
    if (
        not isinstance(default_agent.get("agent_instructions"), str)
        or not default_agent["agent_instructions"].strip()
    ):
        raise ValueError(
            "agent_config.prompts.default_agent.agent_instructions is missing"
        )
    if (
        not isinstance(default_agent.get("greeting_instructions"), str)
        or not default_agent["greeting_instructions"].strip()
    ):
        raise ValueError(
            "agent_config.prompts.default_agent.greeting_instructions is missing"
        )

    structured_output = cfg.get("structured_output")
    fields = (
        structured_output.get("fields") if isinstance(structured_output, dict) else None
    )
    if not isinstance(fields, list) or not all(
        isinstance(field, dict)
        and isinstance(field.get("name"), str)
        and field["name"].strip()
        and field.get("type") in _JSON_TYPES
        and isinstance(field.get("description"), str)
        for field in fields
    ):
        raise ValueError("agent_config.structured_output.fields is missing or invalid")

    return json.dumps(cfg, ensure_ascii=False)


def _record_tool_event(name: str, arguments: dict | None = None) -> None:
    """Append a tool call record to job userdata when a job context is active."""
    try:
        userdata = get_job_context().proc.userdata
    except RuntimeError:
        return
    events = userdata.setdefault("tool_calls", [])
    events.append(
        {
            "name": name,
            "arguments": _to_json_serializable(arguments or {}),
            "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
    )


def _resolve_metadata(ctx: JobContext) -> tuple[str, bool, bool]:
    """Resolve agent metadata for production, debugger, or simulation runs.

    Returns (metadata_json, is_simulated_or_fake, is_text_simulation).
    """
    metadata = ctx.job.metadata
    if metadata:
        return metadata, False, False

    sim = ctx.simulation_context()
    if sim is not None:
        is_text_sim = _is_text_simulation(sim)
        userdata = sim.userdata()
        if not isinstance(userdata, dict):
            raise ValueError("simulation userdata must be a JSON object")
        if "agent_config" in userdata:
            return _validate_agent_config(userdata["agent_config"]), True, is_text_sim
        if "config" in userdata:
            config_path = userdata["config"]
            if not isinstance(config_path, str) or not config_path.strip():
                raise ValueError("simulation userdata.config must be a non-empty path")
            path = Path(__file__).resolve().parents[1] / config_path
            if not path.is_file():
                raise ValueError(
                    f"simulation userdata.config file not found: {config_path}"
                )
            return (
                _validate_agent_config(path.read_text(encoding="utf-8")),
                True,
                is_text_sim,
            )
        raise ValueError("simulation userdata is missing required 'agent_config'")

    if ctx.is_fake_job():
        path = Path(__file__).resolve().parents[1] / "config.json"
        return path.read_text(encoding="utf-8"), True, False

    raise ValueError("job metadata is missing")


class UserDataTask(AgentTask):
    def __init__(
        self,
        agent_instructions: str,
        cfg: dict,
        extra_tools: list | None = None,
        *,
        is_text_sim: bool = False,
        on_text_sim_complete: Callable[[RunContext], None] | None = None,
    ):
        self._is_text_sim = is_text_sim
        self._on_text_sim_complete = on_text_sim_complete
        self._p = cfg["prompts"]["user_data_task"]
        fields = cfg["structured_output"]["fields"]
        self._field_names = {
            field["name"]
            for field in fields
            if re.fullmatch(r"PDA-[0-9]{3}", field["name"])
        }
        wrapped_instructions = (
            self._p["no_greet_prefix"]
            + agent_instructions
            + "\n"
            + self._p["task_instructions"]
            + self._p["no_goodbye_suffix"]
        )
        if self._field_names:
            wrapped_instructions += (
                "\n이 통화 종료 규칙은 앞의 진행 지시보다 우선합니다. "
                "상대가 통화를 끊거나 은행 등 공식 창구로 직접 확인하겠다고 하면 "
                "추가 질문이나 설명 없이 바로 record_user_data 도구를 호출하세요. "
                "한 차례 설명 뒤에도 남은 항목을 분명히 거절하면 같은 도구를 호출하세요. "
                "종료할 때는 도구만 호출하세요. 작별 인사는 시스템이 한 번 전합니다."
            )
        self._partial_results: list[dict] = []
        self._publish_lock = asyncio.Lock()
        # Fields come from prompt.json, so the tool schema is built at runtime.
        edit_tool = function_tool(
            self._edit_user_data_list,
            raw_schema={
                "name": "edit_user_data_list",
                "description": "Update the partial list: add a new data point to the running list.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        f["name"]: {
                            "type": _JSON_TYPES[f["type"]],
                            "description": f["description"],
                        }
                        for f in fields
                    },
                },
            },
        )
        super().__init__(
            instructions=wrapped_instructions,
            tools=[*(extra_tools or []), edit_tool],
        )

    async def on_enter(self):
        if self._is_text_sim:
            # In text simulations, DefaultAgent.on_enter() already emitted the
            # agent's opening greeting as Turn 1; wait for the simulated callee's reply.
            return
        await self.session.generate_reply(
            instructions=self._p["on_enter_instructions"],
            allow_interruptions=True,
            tool_choice="auto",
        )

    def _complete_collection(self, context: RunContext) -> None:
        if self.done():
            return
        if self._is_text_sim and self._on_text_sim_complete is not None:
            self._on_text_sim_complete(context)
        self.complete(list(self._partial_results))

    async def _edit_user_data_list(self, context: RunContext, raw_arguments: dict):
        self._partial_results.append(raw_arguments)
        _record_tool_event("edit_user_data_list", raw_arguments)
        count = len(self._partial_results)
        try:
            await asyncio.wait_for(self._publish_user_data(), timeout=2)
        except Exception:
            logger.warning(
                "Could not publish collected user data as participant attributes"
            )
        if self._field_names and self._field_names <= self._merged().keys():
            self._complete_collection(context)
            return None
        return self._p["edit_user_data_list_tool_response"].replace(
            "{count}", str(count)
        )

    def _merged(self) -> dict:
        merged = {}
        for result in self._partial_results:
            for code, value in result.items():
                if code not in self._field_names or type(value) not in (
                    str,
                    int,
                    float,
                ):
                    continue
                text = str(value).strip()
                if text:
                    merged[code] = text[:200]
        return merged

    async def _publish_user_data(self):
        async with self._publish_lock:
            await get_job_context().room.local_participant.set_attributes(
                self._merged()
            )

    @function_tool(name="record_user_data")
    async def record_user_data(self, context: RunContext):
        """Call when the user confirms the list is complete.

        Finish with what was collected if the user clearly refuses the remaining items
        again after one explanation. Call immediately if the user says they will hang up
        or verify through an official channel. Never stall with waiting or processing lines.
        """
        _record_tool_event("record_user_data", {})
        self._complete_collection(context)


class DefaultAgent(Agent):
    def __init__(self, metadata, *, is_text_sim: bool = False) -> None:
        self._is_text_sim = is_text_sim
        self._text_sim_handoff_futs: list[asyncio.Future[None]] = []
        self._cfg = _load_config(metadata)
        self._p = self._cfg["prompts"]
        da = self._p["default_agent"]
        self._agent_instructions = da["agent_instructions"]
        super().__init__(
            instructions="",
            tools=[
                EndCallTool(
                    extra_description=da["end_call_tool"]["extra_description"],
                    end_instructions=da["end_call_tool"]["end_instructions"],
                    delete_room=True,
                    # 인사 중에 모델이 end_call을 불러 방을 지우지 않게 한다.
                    ignore_on_enter=True,
                ),
            ],
        )

    def _hold_text_sim_run_state(self, context: RunContext) -> None:
        """Keep text-sim RunResult open until _finish_data_collection() speaks goodbye.

        When record_user_data() or the final edit_user_data_list() returns None, the
        tool speech handle finishes immediately while TaskGroup is still handing back to
        DefaultAgent. Holding a watched Future on _global_run_state prevents remote_session
        from returning an empty RunInputResponse (END_REASON_EMPTY_RESPONSE) before
        session.say(end_instructions) attaches to the same turn.
        """
        session = getattr(context, "session", None)
        run_state = getattr(session, "_global_run_state", None)
        if isinstance(run_state, RunResult) and not run_state.done():
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            run_state._watch_handle(fut)
            self._text_sim_handoff_futs.append(fut)

    def _release_text_sim_run_states(self) -> None:
        while self._text_sim_handoff_futs:
            fut = self._text_sim_handoff_futs.pop()
            if not fut.done():
                fut.set_result(None)

    async def on_enter(self):
        da = self._p["default_agent"]
        greeting_instructions = da["greeting_instructions"]
        if self._is_text_sim:
            # In text simulations, LiveKit's simulator sends a fallback user turn if
            # the agent stays silent for ~2s, while Gemini Live cold-connect takes >5s.
            # Emit the scenario's opening greeting immediately via session.say() so
            # the agent always initiates Turn 1 and records it in chat_ctx.
            await self.session.say(
                greeting_instructions,
                allow_interruptions=True,
                add_to_chat_ctx=True,
            )
        else:
            # The greeting must not ask a question — the first data collection task
            # asks the opening question. Without this guardrail the LLM tends to end
            # with an open-ended prompt ("How can I help?"), which collides with the
            # task's first turn.
            no_question_guardrail = da["no_question_guardrail"]
            await self.session.generate_reply(
                instructions="\n".join(
                    part
                    for part in (
                        self._agent_instructions,
                        greeting_instructions,
                        no_question_guardrail,
                    )
                    if part
                ),
                allow_interruptions=True,
            )
        # Propagate HTTP/client/MCP tools into each data collection task so
        # they're callable mid-task (e.g. looking up a customer record while
        # collecting details). EndCallTool is excluded here — it's invoked
        # programmatically in _finish_data_collection.
        _task_tools = [t for t in self.tools if not isinstance(t, EndCallTool)]
        # TaskGroup can only summarize with session.llm (a RealtimeModel here, which
        # can't), so it's off and _summarize_chat_ctx does it with a text LLM below.
        task_group = TaskGroup(chat_ctx=self.chat_ctx, summarize_chat_ctx=False)
        task_group.add(
            lambda _ai=self._agent_instructions, _tools=_task_tools: UserDataTask(
                agent_instructions=_ai,
                cfg=self._cfg,
                extra_tools=_tools,
                is_text_sim=self._is_text_sim,
                on_text_sim_complete=self._hold_text_sim_run_state,
            ),
            id="user_data",
            description=self._p["user_data_task"]["task_group_description"],
        )
        try:
            group_result = await task_group
        except (ToolError, asyncio.CancelledError):
            self._release_text_sim_run_states()
            logger.info(
                "data collection task group cancelled (participant likely disconnected)"
            )
            return

        await self._finish_data_collection(group_result.task_results)

    async def _finish_data_collection(self, task_results):
        """Serialize results, speak goodbye, and end the session."""
        serialized = _to_json_serializable(task_results)
        get_job_context().proc.userdata["dc_results"] = serialized
        fdc = self._p["finish_data_collection"]
        end_instructions = fdc["end_instructions"]

        try:
            # Remove EndCallTool from active tools so the LLM cannot call it
            # spontaneously during the goodbye speech (it is invoked programmatically below).
            await self.update_tools(
                [t for t in self.tools if not isinstance(t, EndCallTool)]
            )

            if self._is_text_sim:
                speech_handle = self.session.say(
                    end_instructions,
                    add_to_chat_ctx=True,
                )
            else:
                speech_handle = self.session.generate_reply(
                    instructions=fdc["goodbye_prompt_template"].replace(
                        "{end_instructions}", end_instructions
                    ),
                    tool_choice="none",
                )

            try:
                await speech_handle
            except ConnectionError:
                logger.debug("user disconnected during goodbye speech")
        finally:
            self._release_text_sim_run_states()

        if self._is_text_sim and _TEXT_SIM_GOODBYE_FLUSH_SECONDS > 0:
            await asyncio.sleep(_TEXT_SIM_GOODBYE_FLUSH_SECONDS)

        try:
            # Goodbye has already played, so there is no model reply to wait for.
            _record_tool_event("end_call", {})
            end_call_tool = EndCallTool(end_instructions=None, delete_room=True)
            tool_ctx = llm.ToolContext([end_call_tool])
            end_call_id = utils.shortuuid("fnc_")
            tool_call = llm.FunctionToolCall(
                call_id=end_call_id,
                name="end_call",
                arguments="{}",
            )
            fnc_call = FunctionCall(
                call_id=end_call_id,
                name="end_call",
                arguments="{}",
            )
            call_ctx = RunContext(
                session=self.session,
                speech_handle=speech_handle,
                function_call=fnc_call,
            )
            result = await execute_function_call(
                tool_call,
                tool_ctx,
                call_ctx=call_ctx,
            )
            if result.raw_exception is not None:
                logger.error("end_call tool failed", exc_info=result.raw_exception)
        except (ConnectionError, RuntimeError):
            logger.debug("room already disconnected during end-call teardown")


async def _send_dc_summary(ctx: JobContext) -> None:
    """Delete the room and prepare the completed survey's webhook payload after recording stops."""
    dc_results = ctx.proc.userdata.get("dc_results")
    sim_fn = getattr(ctx, "simulation_context", None)
    sim = sim_fn() if callable(sim_fn) else None
    run_id = getattr(sim, "simulation_run_id", None) if sim is not None else None
    if isinstance(run_id, str) and run_id:
        job_id = getattr(sim, "simulation_job_id", None)
        room_name = getattr(getattr(ctx, "room", None), "name", None)
        summary = {
            "simulation_run_id": run_id,
            "simulation_job_id": job_id if isinstance(job_id, str) else None,
            "room_name": room_name if isinstance(room_name, str) else None,
            "dc_results": _to_json_serializable(dc_results),
            "tool_calls": _to_json_serializable(
                ctx.proc.userdata.get("tool_calls", [])
            ),
        }
        logger.info(
            "SIMULATION_TOOL_SUMMARY %s", json.dumps(summary, ensure_ascii=False)
        )

    if dc_results is None:
        return

    if _is_text_simulation(sim) and _TEXT_SIM_DELETE_ROOM_DELAY_SECONDS > 0:
        # Let LiveKit's text simulator receive and finalize the closing text stream
        # over the WebRTC data channel before deleting the room server-side.
        await asyncio.sleep(_TEXT_SIM_DELETE_ROOM_DELAY_SECONDS)

    # The agent ended the call. Room io is closed by now, so the goodbye transcript is sent;
    # delete the room here so the app ends the call without waiting for the recording upload
    # that runs after this callback. EndCallTool's later delete gets NOT_FOUND, which is ignored.
    await ctx.delete_room()

    ended_at = datetime.now(timezone.utc)
    report = ctx.make_session_report()
    body = {  # noqa: F841 - webhook POST is currently disabled
        "job_id": report.job_id,
        "room_id": report.room_id,
        "room": report.room,
        "started_at": datetime.fromtimestamp(report.started_at, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
        if report.started_at
        else None,
        "ended_at": ended_at.isoformat().replace("+00:00", "Z"),
        "summary": None,
        "results": dc_results,
    }

    # import aiohttp
    # try:
    #     session = utils.http_context.http_session()
    #     timeout = aiohttp.ClientTimeout(total=10)
    #     resp = await asyncio.shield(
    #         session.post(
    #             "https://localhost:8080",
    #             timeout=timeout,
    #             json=body,
    #         )
    #     )
    #     if resp.status >= 400:
    #         raise ToolError(f"error: HTTP {resp.status}: {resp.reason}")
    #     await resp.release()
    # except ToolError:
    #     raise
    # except (TimeoutError, aiohttp.ClientError) as e:
    #     raise ToolError(f"error: {e!s}") from e


server = AgentServer()


@server.rtc_session(
    agent_name="assistant-capstone-2026", on_session_end=_send_dc_summary
)
async def entrypoint(ctx: JobContext):
    metadata, is_sim_or_fake, is_text_sim = _resolve_metadata(ctx)
    if not ctx.is_fake_job():
        # The backend (and LiveKit simulations) can dispatch the agent before the
        # callee/simulated user joins; wait so Turn 1 isn't sent into an empty room.
        await ctx.wait_for_participant()

    session = AgentSession(
        llm=google.realtime.RealtimeModel(
            # `or`: an empty value copied from .env.example still falls back.
            model=os.getenv("REALTIME_MODEL") or "gemini-3.1-flash-live-preview",
            vertexai=False,
            api_version="v1beta",
            voice=os.getenv("REALTIME_VOICE") or "Puck",
            thinking_config={
                "thinking_level": "low",  # "low", "medium", "high" 중 선택
            },
        )
    )
    ctx.proc.userdata["dc_results"] = None
    ctx.proc.userdata["tool_calls"] = []

    if is_sim_or_fake:

        @session.on("function_tools_executed")
        def _on_tools_executed(ev) -> None:
            for call in ev.function_calls:
                if call.name in {"edit_user_data_list", "record_user_data"}:
                    continue
                try:
                    parsed_args = json.loads(call.arguments) if call.arguments else {}
                except json.JSONDecodeError:
                    parsed_args = {"raw": call.arguments}
                if not isinstance(parsed_args, dict):
                    parsed_args = {"value": parsed_args}
                _record_tool_event(call.name, parsed_args)

    await session.start(
        agent=DefaultAgent(metadata, is_text_sim=is_text_sim),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(
                noise_cancellation=ai_coustics.audio_enhancement(
                    model=ai_coustics.EnhancerModel.QUAIL_VF_S,
                ),
            ),
        ),
    )

    if not is_text_sim:
        background_audio = BackgroundAudioPlayer(
            ambient_sound=AudioConfig(BuiltinAudioClip.OFFICE_AMBIENCE, volume=1.0),
        )

        await background_audio.start(room=ctx.room, agent_session=session)


if __name__ == "__main__":
    cli.run_app(server)
