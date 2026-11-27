"""Disk-backed agent state and commands, shared by the API and agent process."""
import asyncio
import time
from uuid import uuid4

from models import LiveConnectionStatus
from record_store import read_json, unix_ms, write_json
from settings import AGENT_FINISH_POLL_MS

STALE_AFTER_MS = 20000
AGENT_START_TIMEOUT_MS = 30000


def live_state(status, **values):
    now = unix_ms()
    return LiveConnectionStatus(status=status, updatedAtUnixMs=now,
                                heartbeatAtUnixMs=now, **values).model_dump(mode="json")


class ConnectionConflict(ValueError):
    pass


class LiveConnectionStore:
    def __init__(self, records):
        self.records = records

    async def status(self, training_id, session):
        directory = self.records.directory(training_id)
        finished = await asyncio.to_thread(read_json, directory / "finish.json")
        if finished:
            return live_state("ended", endReason=finished.get("endReason"))
        state = await asyncio.to_thread(read_json, directory / "connection.json")
        if state is None:
            # 벨이 울리는 동안에는 에이전트가 시작할 수 없다.
            room = await asyncio.to_thread(read_json, directory / "room.json")
            started_at = (room or {}).get("createdAtUnixMs", session["createdAtUnixMs"])
            waiting = unix_ms() - started_at <= AGENT_START_TIMEOUT_MS
            return live_state("connecting" if waiting else "unavailable", code="agent_starting" if waiting else "agent_unavailable")
        if state["status"] != "ended" and unix_ms() - state["heartbeatAtUnixMs"] > STALE_AFTER_MS:
            state = {**state, "status": "unavailable", "canRetry": False,
                     "nextRetryAtUnixMs": None, "code": "agent_unavailable"}
        return LiveConnectionStatus.model_validate(state).model_dump(mode="json")

    async def reconnect(self, training_id, session, request):
        directory = self.records.directory(training_id)
        payload = request.model_dump(mode="json")
        async with self.records.locks.setdefault(training_id, asyncio.Lock()):
            if await asyncio.to_thread(read_json, directory / "finish.json"):
                raise ConnectionConflict("이미 종료된 훈련입니다.")
            previous = await asyncio.to_thread(read_json, directory / "connection-command.json")
            if previous and previous["requestId"] == payload["requestId"]:
                if previous != payload:
                    raise ConnectionConflict("같은 요청 ID의 내용은 변경할 수 없습니다.")
                return  # An identical network retry never starts another connection attempt.
            state = await self.status(training_id, session)
            if state["status"] != "retry_exhausted" or not state["canRetry"]:
                raise ConnectionConflict("현재 수동 재연결을 요청할 수 없습니다.")
            if state["outageId"] != payload["outageId"]:
                raise ConnectionConflict("최신 연결 상태를 다시 확인해 주세요.")
            # Only an unacknowledged command for this outage owns the slot.
            # A prior outage may leave a command behind after an agent restart;
            # never expire a current command by age or force-release its lock.
            if (previous and previous["outageId"] == state["outageId"]
                    and previous["requestId"] != state["lastCommandId"]):
                raise ConnectionConflict("이미 재연결 요청을 처리하고 있습니다.")
            await asyncio.to_thread(write_json, directory / "connection-command.json", payload)


class LiveConnectionControl:
    """One controller per job; finishing always takes priority over reconnecting."""
    def __init__(self, directory, on_end=None, *, poll_seconds=AGENT_FINISH_POLL_MS / 1000, heartbeat_seconds=5):
        self.directory, self.on_end = directory, on_end
        self.poll_seconds, self.heartbeat_seconds = poll_seconds, heartbeat_seconds
        self.state = live_state("connecting")
        self.lock = asyncio.Lock()
        self.stopped, self.retry_requested = asyncio.Event(), asyncio.Event()
        self.watch_task = None

    async def start(self):
        if self.watch_task is None:
            await self.update("connecting")
            self.watch_task = asyncio.create_task(self._watch())

    async def update(self, status=None, **values):
        async with self.lock:
            if self.stopped.is_set():
                status = "ended"
                values.update(canRetry=False, nextRetryAtUnixMs=None)
            now = unix_ms()
            candidate = {**self.state, **values, "status": status or self.state["status"],
                         "updatedAtUnixMs": now, "heartbeatAtUnixMs": now}
            candidate = LiveConnectionStatus.model_validate(candidate).model_dump(mode="json")
            await asyncio.to_thread(write_json, self.directory / "connection.json", candidate)
            self.state = candidate

    async def ended(self):
        return self.stopped.is_set() or await asyncio.to_thread(
            lambda: (self.directory / "finish.json").exists())

    async def complete(self):
        if await self.ended():
            return False
        self.stopped.set()
        self.retry_requested.set()
        await self.update("ended", endReason="completed")
        return True

    async def delay(self, seconds):
        try:
            await asyncio.wait_for(self.stopped.wait(), timeout=seconds)
        except TimeoutError:
            pass
        return not await self.ended()

    async def wait_for_retry(self):
        await self.retry_requested.wait()
        self.retry_requested.clear()
        return not await self.ended()

    async def _watch(self):
        beat = time.monotonic()
        try:
            while not self.stopped.is_set():
                if await self.ended():
                    self.stopped.set()
                    self.retry_requested.set()
                    await self.update("ended", canRetry=False, nextRetryAtUnixMs=None)
                    if self.on_end:
                        self.on_end()
                    return
                command = await asyncio.to_thread(read_json, self.directory / "connection-command.json")
                if (command and self.state["status"] == "retry_exhausted"
                        and command["outageId"] == self.state["outageId"]
                        and command["requestId"] != self.state["lastCommandId"]):
                    await self.update("reconnecting", canRetry=False, attempt=0,
                                      retryMode="manual", maxAttempts=1,
                                      lastCommandId=command["requestId"])
                    self.retry_requested.set()
                if time.monotonic() - beat >= self.heartbeat_seconds:
                    await self.update()
                    beat = time.monotonic()
                await self.delay(self.poll_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Storage/control failure must not leave an unobservable live call running.
            self.stopped.set()
            self.retry_requested.set()
            if self.on_end:
                self.on_end()
            raise

    async def close(self):
        self.stopped.set()
        self.retry_requested.set()
        if self.watch_task:
            self.watch_task.cancel()
            await asyncio.gather(self.watch_task, return_exceptions=True)
        await self.update("ended", canRetry=False, nextRetryAtUnixMs=None)

    async def exhausted(self, outage_id, mode="automatic"):
        limit = 1 if mode == "manual" else 3
        code = "gemini_manual_retry_failed" if mode == "manual" else "gemini_retry_exhausted"
        await self.update("retry_exhausted", attempt=limit, maxAttempts=limit, retryMode=mode,
                          outageId=outage_id, canRetry=True, code=code, nextRetryAtUnixMs=None)

    async def reconnecting(self, attempt, outage_id, delay, mode="automatic"):
        await self.update("reconnecting", attempt=attempt, outageId=outage_id, canRetry=False,
                          retryMode=mode, maxAttempts=1 if mode == "manual" else 3,
                          code="gemini_connection_lost", nextRetryAtUnixMs=unix_ms() + round(delay * 1000))

    async def connected(self):
        await self.update("connected", attempt=0, canRetry=False, code=None, nextRetryAtUnixMs=None)

    @staticmethod
    def new_outage():
        return str(uuid4())
