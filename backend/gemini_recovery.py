"""Bounded Gemini reconnection adapter for livekit-agents/google 1.8.12.

The pinned plugin has no public retry lifecycle hook. Keep its protocol, context
and resumption handling, overriding only the connection loop and readiness hook.
SDK upgrades must run the real-WebSocket regression tests for this adapter.
"""
import asyncio
import logging
import time

from google.genai import types
from livekit.agents import APIConnectOptions
from livekit.plugins.google.realtime.realtime_api import RealtimeModel, RealtimeSession

logger = logging.getLogger("voicephishing.gemini")


class RecoveringRealtimeModel(RealtimeModel):
    def __init__(self, connection, *, retry_delays=(1, 2, 4), stable_seconds=10, connect_timeout=10, **options):
        self.connection = connection
        self.retry_delays, self.stable_seconds = retry_delays, stable_seconds
        self.connect_timeout = connect_timeout
        if len(retry_delays) != 3 or any(delay < 0 for delay in retry_delays):
            raise ValueError("Exactly three nonnegative retry delays are required")
        # This adapter owns the budget; nested SDK retries would multiply attempts.
        super().__init__(**options, conn_options=APIConnectOptions(max_retry=0, timeout=10))

    def session(self, *, turn_detection_disabled=False):
        session = RecoveringRealtimeSession(self)
        self._sessions.add(session)
        return session


class RecoveringRealtimeSession(RealtimeSession):
    def __init__(self, model):
        self.connection = model.connection
        self.retry_delays, self.stable_seconds = model.retry_delays, model.stable_seconds
        self.connect_timeout = model.connect_timeout
        self.stopping, self.audio_ready = False, False
        self.connected_at = None
        self.ready = asyncio.Event()
        self.audio_sent = self.audio_dropped = 0
        self.audio_logged_at = time.monotonic()
        super().__init__(model)

    def _emit_error(self, error, recoverable):
        # The outer loop owns the fallback. Do not let AgentSession close while
        # waiting for the user's decision. Capture still records a partial call.
        self.audio_ready = False
        super()._emit_error(error, recoverable=True)

    async def _send_task(self, session):
        # The SDK has completed setup and restored context before this hook.
        if await self.connection.ended():
            return
        self.connected_at = time.monotonic()
        await self.connection.connected()
        if await self.connection.ended():
            return
        self.audio_ready = True
        self.ready.set()
        await super()._send_task(session)

    def _handle_go_away(self, go_away):
        # Route planned provider restarts through the same bounded setup watchdog.
        self._session_error = ConnectionError("Gemini requested reconnection")
        self._mark_restart_needed(on_error=True)

    def push_audio(self, frame):
        # Do not accumulate microphone audio while offline or awaiting a choice.
        if self.audio_ready and not self.stopping and not self.connection.stopped.is_set():
            super().push_audio(frame)
            self.audio_sent += 1
        else:
            self.audio_dropped += 1
        # 디버깅: 내 목소리가 Gemini로 실제로 가는지 5초마다 센다. 보낸 게 0이면 우리 쪽에서 버리는 것.
        now = time.monotonic()
        if now - self.audio_logged_at >= 5:
            logger.info("마이크 → Gemini: 최근 %.0f초 동안 보냄 %d조각 / 버림 %d조각 (audio_ready=%s)",
                        now - self.audio_logged_at, self.audio_sent, self.audio_dropped, self.audio_ready)
            self.audio_sent = self.audio_dropped = 0
            self.audio_logged_at = now

    def _discard_queued_audio(self):
        pending = []
        while not self._msg_ch.empty():
            event = self._msg_ch.recv_nowait()
            if not isinstance(event, types.LiveClientRealtimeInput) or not (event.audio or event.video):
                pending.append(event)
        for event in pending:
            self._msg_ch.send_nowait(event)

    async def _connect_once(self):
        self.ready.clear()
        transport = asyncio.create_task(super()._main_task())
        ready = asyncio.create_task(self.ready.wait())
        try:
            done, _pending = await asyncio.wait({transport, ready}, timeout=self.connect_timeout,
                                               return_when=asyncio.FIRST_COMPLETED)
            if not done:
                self._emit_error(TimeoutError("Gemini setup timed out"), recoverable=True)
                return
            await transport
        finally:
            for task in (transport, ready):
                if not task.done():
                    task.cancel()
            await asyncio.gather(transport, ready, return_exceptions=True)

    async def _main_task(self):
        attempts, outage_id = 0, None
        mode = "automatic"
        await self.connection.start()
        try:
            while not self.stopping and not await self.connection.ended():
                try:
                    await self._connect_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass  # Provider details are logged by the SDK, never returned to the app.
                if self.stopping or self._msg_ch.closed or await self.connection.ended():
                    return
                self.audio_ready = False
                self._discard_queued_audio()
                if self.connected_at is not None and time.monotonic() - self.connected_at >= self.stable_seconds:
                    attempts, outage_id = 0, None
                    mode = "automatic"
                self.connected_at = None
                outage_id = outage_id or self.connection.new_outage()
                limit = 1 if mode == "manual" else 3
                if attempts == limit:
                    await self.connection.exhausted(outage_id, mode)
                    if not await self.connection.wait_for_retry():
                        return
                    attempts, outage_id = 0, self.connection.new_outage()
                    mode = "manual"
                attempts += 1
                delay = 0 if mode == "manual" else self.retry_delays[attempts - 1]
                await self.connection.reconnecting(attempts, outage_id, delay, mode)
                if not await self.connection.delay(delay):
                    return
        finally:
            self.audio_ready = False

    async def aclose(self):
        self.stopping = True
        self.audio_ready = False
        await super().aclose()
