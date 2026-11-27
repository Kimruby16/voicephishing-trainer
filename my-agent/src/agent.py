import asyncio
import json
import logging
import os
import re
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


def _load_config(jsonstring) -> dict:
    return json.loads(
        jsonstring
        # Path(__file__).with_name("prompt.json").read_text(encoding="utf-8")
    )


class UserDataTask(AgentTask):
    def __init__(
        self, agent_instructions: str, cfg: dict, extra_tools: list | None = None
    ):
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
        await self.session.generate_reply(
            instructions=self._p["on_enter_instructions"],
            allow_interruptions=True,
            tool_choice="auto",
        )

    async def _edit_user_data_list(self, context: RunContext, raw_arguments: dict):
        self._partial_results.append(raw_arguments)
        count = len(self._partial_results)
        try:
            await asyncio.wait_for(self._publish_user_data(), timeout=2)
        except Exception:
            logger.warning(
                "Could not publish collected user data as participant attributes"
            )
        if self._field_names and self._field_names <= self._merged().keys():
            if not self.done():
                self.complete(list(self._partial_results))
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
        self.complete(list(self._partial_results))


class DefaultAgent(Agent):
    def __init__(self, metadata) -> None:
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

    async def on_enter(self):
        da = self._p["default_agent"]
        greeting_instructions = da["greeting_instructions"]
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
                agent_instructions=_ai, cfg=self._cfg, extra_tools=_tools
            ),
            id="user_data",
            description=self._p["user_data_task"]["task_group_description"],
        )
        try:
            group_result = await task_group
        except (ToolError, asyncio.CancelledError):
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

        # Remove EndCallTool from active tools so the LLM cannot call it
        # spontaneously during the goodbye speech (it is invoked programmatically below).
        await self.update_tools(
            [t for t in self.tools if not isinstance(t, EndCallTool)]
        )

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

        try:
            # Goodbye has already played, so there is no model reply to wait for.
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
    if dc_results is None:
        return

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
    metadata = ctx.job.metadata
    sim = ctx.simulation_context() if not metadata else None
    if not metadata and (ctx.is_fake_job() or sim is not None):
        # The debugger and scenario runner dispatch without scenario metadata.
        config = sim.userdata().get("config") if sim is not None else None
        metadata = (
            Path(__file__).resolve().parents[1] / (config or "config.json")
        ).read_text(encoding="utf-8")
    else:
        # The backend creates the room before the trainee joins, so the agent can
        # arrive first; wait so the greeting isn't spoken into an empty room.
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

    await session.start(
        agent=DefaultAgent(metadata),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            audio_input=room_io.AudioInputOptions(
                noise_cancellation=ai_coustics.audio_enhancement(
                    model=ai_coustics.EnhancerModel.QUAIL_VF_S,
                ),
            ),
        ),
    )

    background_audio = BackgroundAudioPlayer(
        ambient_sound=AudioConfig(BuiltinAudioClip.OFFICE_AMBIENCE, volume=1.0),
    )

    await background_audio.start(room=ctx.room, agent_session=session)


if __name__ == "__main__":
    cli.run_app(server)
