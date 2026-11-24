"""Recovery evidence against a local WebSocket, not the real Gemini service."""
import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from google.genai import types
from livekit import rtc
from websockets.asyncio.server import serve

from gemini_recovery import RecoveringRealtimeModel
from live_connection import LiveConnectionControl, live_state
from record_store import read_json, unix_ms, write_json
from server import create_app
from settings import Settings


def app_for(directory):
    return create_app(Settings(data_dir=directory, livekit_url="wss://test.livekit.cloud",
        livekit_api_key="test-key", livekit_api_secret="test-secret-with-at-least-thirty-two-characters",
        capture_wait_seconds=0.02))


def new_training(client):
    response = client.post("/api/livekit/token", json={"scenarioId": "scenario-prosecutor-01"})
    access = response.json()["recording"]
    return access["trainingId"], {"Authorization": "Bearer " + access["recordToken"]}


def decision_state(directory, **changes):
    state = live_state("retry_exhausted", attempt=3, outageId=str(uuid4()), canRetry=True,
                       code="gemini_retry_exhausted")
    state.update(changes)
    write_json(directory / "connection.json", state)
    return state


def test_connection_contract_authentication_stale_agent_and_closed_training(tmp_path):
    with TestClient(app_for(tmp_path)) as client:
        training_id, headers = new_training(client)
        url = f"/api/training/{training_id}/connection"
        directory = tmp_path / training_id
        assert client.get(url).status_code == 404
        assert client.get(url, headers=headers).json()["status"] == "connecting"
        state = decision_state(directory)
        exhausted = client.get(url, headers=headers).json()
        assert exhausted["canRetry"] is True
        assert exhausted["retryMode"] == "automatic" and exhausted["maxAttempts"] == 3
        assert exhausted["failureSource"] == "gemini_connection" and exhausted["retryTarget"] == "gemini"
        state["heartbeatAtUnixMs"] -= 21000
        write_json(directory / "connection.json", state)
        stale = client.get(url, headers=headers).json()
        assert stale["status"] == "unavailable" and stale["canRetry"] is False
        assert stale["failureSource"] == "agent" and stale["retryTarget"] is None
        payload = {"requestId": str(uuid4()), "outageId": state["outageId"]}
        assert client.post(url + "/retry", headers=headers, json=payload).status_code == 409
        write_json(directory / "connection.json", live_state("ended", endReason="completed"))
        assert client.get(url, headers=headers).json()["endReason"] == "completed"
        write_json(directory / "finish.json", {"endReason": "interrupted"})
        ended = client.get(url, headers=headers).json()
        assert ended["status"] == "ended" and ended["failureSource"] is None and ended["retryTarget"] is None
        assert ended["endReason"] == "interrupted"
        assert client.post(url + "/retry", headers=headers, json=payload).status_code == 409


def test_manual_retry_is_authorized_idempotent_and_rejects_stale_or_duplicate_commands(tmp_path):
    with TestClient(app_for(tmp_path)) as client:
        training_id, headers = new_training(client)
        other_id, other_headers = new_training(client)
        url = f"/api/training/{training_id}/connection/retry"
        directory = tmp_path / training_id
        state = decision_state(directory)
        payload = {"requestId": str(uuid4()), "outageId": state["outageId"]}
        assert client.post(url, headers=other_headers, json=payload).status_code == 404
        assert not (tmp_path / other_id / "connection-command.json").exists()
        assert client.post(url, headers=headers, json={**payload, "outageId": str(uuid4())}).status_code == 409
        assert client.post(url, headers=headers, content="{}").status_code == 415
        assert client.post(url, headers=headers, json=payload).status_code == 202
        before = (directory / "connection-command.json").read_bytes()
        assert client.post(url, headers=headers, json=payload).status_code == 202
        assert (directory / "connection-command.json").read_bytes() == before
        assert client.post(url, headers=headers, json={**payload, "outageId": str(uuid4())}).status_code == 409
        assert client.post(url, headers=headers, json={**payload, "requestId": str(uuid4())}).status_code == 409
        assert read_json(directory / "connection-command.json") == payload


def test_previous_outage_command_does_not_block_retry_for_current_outage(tmp_path):
    with TestClient(app_for(tmp_path)) as client:
        training_id, headers = new_training(client)
        directory = tmp_path / training_id
        url = f"/api/training/{training_id}/connection/retry"
        old_command = {"requestId": str(uuid4()), "outageId": str(uuid4())}
        write_json(directory / "connection-command.json", old_command)
        previous_bytes = (directory / "connection-command.json").read_bytes()
        # An agent restarted before acknowledging the old command. The current
        # exhausted connection has a new outage ID and no last-command marker.
        state = decision_state(directory, lastCommandId=None)
        stale = {"requestId": str(uuid4()), "outageId": old_command["outageId"]}
        assert client.post(url, headers=headers, json=stale).status_code == 409
        assert (directory / "connection-command.json").read_bytes() == previous_bytes
        current = {"requestId": str(uuid4()), "outageId": state["outageId"]}
        assert client.post(url, headers=headers, json=current).status_code == 202
        assert read_json(directory / "connection-command.json") == current
        assert client.post(url, headers=headers, json=current).status_code == 202


@pytest.mark.parametrize("age_seconds", [0, 86400])
def test_current_outage_pending_command_is_preserved_regardless_of_age(tmp_path, age_seconds):
    with TestClient(app_for(tmp_path)) as client:
        training_id, headers = new_training(client)
        directory = tmp_path / training_id
        url = f"/api/training/{training_id}/connection/retry"
        state = decision_state(directory)
        pending = {"requestId": str(uuid4()), "outageId": state["outageId"]}
        command_file = directory / "connection-command.json"
        write_json(command_file, pending)
        stamp = time.time() - age_seconds
        os.utime(command_file, (stamp, stamp))
        before = command_file.read_bytes()
        replacement = {**pending, "requestId": str(uuid4())}
        assert client.post(url, headers=headers, json=replacement).status_code == 409
        assert command_file.read_bytes() == before
        # Retrying the same accepted request is still safe and never cancels it.
        assert client.post(url, headers=headers, json=pending).status_code == 202
        assert command_file.read_bytes() == before


@pytest.mark.parametrize("status", ["reconnecting", "connected"])
def test_active_connection_is_not_interrupted_by_replacing_an_old_outage_command(tmp_path, status):
    with TestClient(app_for(tmp_path)) as client:
        training_id, headers = new_training(client)
        directory = tmp_path / training_id
        url = f"/api/training/{training_id}/connection/retry"
        command = {"requestId": str(uuid4()), "outageId": str(uuid4())}
        write_json(directory / "connection-command.json", command)
        before = (directory / "connection-command.json").read_bytes()
        state = decision_state(directory, status=status, canRetry=False, lastCommandId=command["requestId"])
        replacement = {"requestId": str(uuid4()), "outageId": state["outageId"]}
        assert client.post(url, headers=headers, json=replacement).status_code == 409
        assert (directory / "connection-command.json").read_bytes() == before
        assert client.get(url.removesuffix("/retry"), headers=headers).json()["status"] == status


def test_previous_training_lock_does_not_block_new_training_or_reconnect(tmp_path):
    async def check():
        app = app_for(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://local") as client:
            async def connect():
                response = await client.post("/api/livekit/token", json={"scenarioId": "scenario-prosecutor-01"})
                assert response.status_code == 200
                access = response.json()["recording"]
                return access["trainingId"], {"Authorization": "Bearer " + access["recordToken"]}

            old_id, old_headers = await connect()
            directory = tmp_path / old_id
            state = decision_state(directory)
            pending = {"requestId": str(uuid4()), "outageId": state["outageId"]}
            write_json(directory / "connection-command.json", pending)
            before = (directory / "connection-command.json").read_bytes()
            old_url = f"/api/training/{old_id}/connection/retry"
            lock = app.state.store.locks.setdefault(old_id, asyncio.Lock())
            async with lock:
                waiting = asyncio.create_task(client.post(old_url, headers=old_headers, json=pending))
                try:
                    await asyncio.sleep(0.02)
                    assert not waiting.done()
                    new_id, new_headers = await asyncio.wait_for(connect(), timeout=2)
                    assert new_id != old_id
                    new_state = decision_state(tmp_path / new_id)
                    new_payload = {"requestId": str(uuid4()), "outageId": new_state["outageId"]}
                    response = await asyncio.wait_for(client.post(
                        f"/api/training/{new_id}/connection/retry", headers=new_headers, json=new_payload), timeout=2)
                    assert response.status_code == 202
                    assert lock.locked()  # Another call must never force-release this lock.
                    assert (directory / "connection-command.json").read_bytes() == before
                finally:
                    waiting.cancel()
                    await asyncio.gather(waiting, return_exceptions=True)
                assert lock.locked()  # Cancelling a waiter must not unlock the active holder.
            # Once the legitimate holder releases, this call can proceed too.
            response = await asyncio.wait_for(client.post(old_url, headers=old_headers, json=pending), timeout=2)
            assert response.status_code == 202 and not lock.locked()
            assert (directory / "connection-command.json").read_bytes() == before
            await app.state.store.close()
    asyncio.run(check())


def test_single_api_instance_serializes_competing_reconnect_commands(tmp_path):
    async def check():
        app = app_for(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://local") as client:
            response = await client.post("/api/livekit/token", json={"scenarioId": "scenario-prosecutor-01"})
            access = response.json()["recording"]
            training_id = access["trainingId"]
            headers = {"Authorization": "Bearer " + access["recordToken"]}
            directory = tmp_path / training_id
            state = decision_state(directory)
            payloads = [{"requestId": str(uuid4()), "outageId": state["outageId"]} for _ in range(2)]
            responses = await asyncio.gather(*(client.post(
                f"/api/training/{training_id}/connection/retry", headers=headers, json=payload) for payload in payloads))
            assert sorted(response.status_code for response in responses) == [202, 409]
            accepted = next(payload for payload, response in zip(payloads, responses) if response.status_code == 202)
            assert read_json(directory / "connection-command.json") == accepted
            await app.state.store.close()
    asyncio.run(check())


async def until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "Recovery did not reach the expected state"
        await asyncio.sleep(0.01)


@asynccontextmanager
async def gemini_socket(actions):
    setups = []
    release = asyncio.Event()

    async def handler(socket):
        setup = json.loads(await socket.recv())
        setups.append(setup)
        action = actions[min(len(setups) - 1, len(actions) - 1)]
        if action == "hang":
            await socket.wait_closed()
            return
        if action == "reject":
            await socket.close(code=1011, reason="local simulated setup failure")
            return
        await socket.send(json.dumps({"setupComplete": {}}))
        await socket.send(json.dumps({"sessionResumptionUpdate": {"resumable": True, "newHandle": "local-resume-handle"}}))
        if action == "go_away":
            await socket.send(json.dumps({"goAway": {"timeLeft": "10s"}}))
            await socket.wait_closed()
        elif action == "delay_drop":
            await asyncio.sleep(0.08)
            await socket.close(code=1011, reason="local later disconnect")
        elif action == "drop":
            await release.wait()
            await socket.close(code=1011, reason="local simulated disconnect")
        else:
            await socket.wait_closed()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}", setups, release


def local_session(connection, url, *, stable_seconds=10):
    model = RecoveringRealtimeModel(connection, retry_delays=(0.01, 0.01, 0.01),
        stable_seconds=stable_seconds, api_key="local-test-key", model="gemini-2.5-flash-native-audio-preview",
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig())
    session = model.session()
    # Route this client's actual Gemini WebSocket protocol to the local stand-in.
    # No transport/connection method is mocked, and production routing is unchanged.
    session._client._api_client._websocket_base_url = lambda http_options=None: url
    session._client._api_client._websocket_ssl_ctx = {}
    return model, session


def test_real_sdk_disconnect_three_failed_retries_waits_for_choice_and_can_end(tmp_path):
    async def check():
        async with gemini_socket(["drop", "reject", "reject", "reject"]) as (url, setups, release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            errors = []
            session.on("error", errors.append)
            try:
                await until(lambda: control.state["status"] == "connected")
                await until(lambda: session.session_resumption_handle is not None)
                release.set()
                await until(lambda: control.state["status"] == "retry_exhausted")
                assert len(setups) == 4  # Original connection plus exactly three retries.
                assert control.state["attempt"] == 3 and control.state["canRetry"]
                assert errors and all(error.recoverable for error in errors)
                assert setups[1]["setup"]["sessionResumption"]["handle"] == "local-resume-handle"
                await asyncio.sleep(0.1)
                assert len(setups) == 4 and not session._main_atask.done()
                session.push_audio(rtc.AudioFrame(data=b"\x00" * 640, sample_rate=16000,
                    num_channels=1, samples_per_channel=320))
                assert session._msg_ch.empty()  # No unbounded offline microphone backlog.
                write_json(tmp_path / "finish.json", {"endReason": "interrupted"})
                await until(lambda: control.state["status"] == "ended")
                await until(lambda: session._main_atask.done())
                assert len(setups) == 4
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


def test_real_sdk_initial_setup_failure_also_retries_exactly_three_times(tmp_path):
    async def check():
        async with gemini_socket(["reject"]) as (url, setups, _release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            try:
                await until(lambda: control.state["status"] == "retry_exhausted")
                assert len(setups) == 4
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


def test_http_manual_retry_resumes_same_sdk_session_without_restarting_training(tmp_path):
    async def check():
        app = app_for(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://local") as client:
            response = await client.post("/api/livekit/token", json={"scenarioId": "scenario-prosecutor-01"})
            access = response.json()["recording"]
            training_id = access["trainingId"]
            headers = {"Authorization": "Bearer " + access["recordToken"]}
            directory = tmp_path / training_id
            base = f"/api/training/{training_id}"
            async with gemini_socket(["drop", "reject", "reject", "reject", "hold"]) as (url, setups, release):
                control = LiveConnectionControl(directory, poll_seconds=0.01)
                model, session = local_session(control, url)
                try:
                    await until(lambda: control.state["status"] == "connected")
                    release.set()
                    await until(lambda: control.state["status"] == "retry_exhausted")
                    state = (await client.get(base + "/connection", headers=headers)).json()
                    command = {"requestId": str(uuid4()), "outageId": state["outageId"]}
                    assert (await client.post(base + "/connection/retry", headers=headers, json=command)).status_code == 202
                    await until(lambda: len(setups) == 5 and control.state["status"] == "connected")
                    assert control.state["lastCommandId"] == command["requestId"]
                    assert control.state["retryMode"] == "manual" and control.state["maxAttempts"] == 1
                    restored = (await client.get(base + "/connection", headers=headers)).json()
                    assert restored["failureSource"] is None and restored["retryTarget"] is None
                    assert len(list(tmp_path.glob("*/session.json"))) == 1
                    assert (await client.post(base + "/connection/retry", headers=headers, json=command)).status_code == 202
                    await asyncio.sleep(0.05)
                    assert len(setups) == 5
                    finish = {"endReason": "interrupted", "endedAtUnixMs": unix_ms(),
                              "clockUncertaintyMs": 0, "buttonPressEvents": []}
                    assert (await client.post(base + "/finish", headers=headers, json=finish)).status_code == 202
                    await until(lambda: control.state["status"] == "ended")
                    assert (await client.get(base + "/connection", headers=headers)).json()["status"] == "ended"
                    assert (await client.post(base + "/connection/retry", headers=headers, json=command)).status_code == 409
                finally:
                    await session.aclose()
                    await model.aclose()
                    await control.close()
                    await app.state.store.close()
    asyncio.run(check())


def test_end_during_backoff_cancels_remaining_attempts(tmp_path):
    async def check():
        async with gemini_socket(["reject"]) as (url, setups, _release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            session.retry_delays = (0.3, 0.3, 0.3)
            try:
                await until(lambda: control.state["status"] == "reconnecting")
                write_json(tmp_path / "finish.json", {"endReason": "interrupted"})
                await until(lambda: session._main_atask.done())
                assert len(setups) == 1
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


def test_silent_setup_times_out_instead_of_hanging_forever(tmp_path):
    async def check():
        async with gemini_socket(["hang"]) as (url, setups, _release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            session.connect_timeout = 0.05
            try:
                await until(lambda: control.state["status"] == "retry_exhausted")
                assert len(setups) == 4
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


@pytest.mark.parametrize("first_action", ["drop", "go_away"])
def test_automatic_retry_restores_connection_before_exhaustion(tmp_path, first_action):
    async def check():
        async with gemini_socket([first_action, "reject", "hold"]) as (url, setups, release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            try:
                release.set()
                await until(lambda: len(setups) == 3 and control.state["status"] == "connected")
                assert control.state["canRetry"] is False
                assert control.state["lastCommandId"] is None
                assert "inputAudioTranscription" in setups[-1]["setup"]
                assert "outputAudioTranscription" in setups[-1]["setup"]
                await asyncio.sleep(0.05)
                assert len(setups) == 3
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


def test_flapping_connections_do_not_reset_retry_budget(tmp_path):
    async def check():
        async with gemini_socket(["drop"]) as (url, setups, release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            try:
                release.set()
                await until(lambda: control.state["status"] == "retry_exhausted")
                assert len(setups) == 4
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


def test_stable_recovery_gives_next_outage_a_new_budget(tmp_path):
    async def check():
        async with gemini_socket(["drop", "delay_drop", "reject", "reject", "reject"]) as (url, setups, release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url, stable_seconds=0.04)
            try:
                release.set()
                await until(lambda: control.state["status"] == "retry_exhausted")
                assert len(setups) == 5  # Original + successful retry, then a new three-retry budget.
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())


def test_each_manual_choice_starts_only_one_attempt_and_end_wins(tmp_path):
    async def check():
        async with gemini_socket(["reject"]) as (url, setups, _release):
            control = LiveConnectionControl(tmp_path, poll_seconds=0.01)
            model, session = local_session(control, url)
            try:
                await until(lambda: control.state["status"] == "retry_exhausted")
                old_outage = control.state["outageId"]
                write_json(tmp_path / "connection-command.json", {
                    "requestId": str(uuid4()), "outageId": old_outage})
                await until(lambda: control.state["status"] == "retry_exhausted"
                            and control.state["outageId"] != old_outage)
                assert len(setups) == 5
                assert control.state["retryMode"] == "manual" and control.state["maxAttempts"] == 1
                assert control.state["attempt"] == 1 and control.state["canRetry"]
                assert control.state["code"] == "gemini_manual_retry_failed"
                await asyncio.sleep(0.1)
                assert len(setups) == 5
                manual_outage = control.state["outageId"]
                write_json(tmp_path / "connection-command.json", {
                    "requestId": str(uuid4()), "outageId": manual_outage})
                await until(lambda: control.state["status"] == "retry_exhausted"
                            and control.state["outageId"] != manual_outage)
                assert len(setups) == 6
                write_json(tmp_path / "finish.json", {"endReason": "interrupted"})
                write_json(tmp_path / "connection-command.json", {
                    "requestId": str(uuid4()), "outageId": control.state["outageId"]})
                await until(lambda: control.state["status"] == "ended")
                await asyncio.sleep(0.05)
                assert len(setups) == 6
            finally:
                await session.aclose()
                await model.aclose()
                await control.close()
    asyncio.run(check())
