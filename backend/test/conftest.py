import json

import pytest

import server


# 토큰 발급이 실제 LiveKit에 방을 만들지 않게 막고, 만든 방에 넘긴 에이전트 지정을 방 이름별로 남긴다.
@pytest.fixture(autouse=True)
def rooms(monkeypatch):
    created = {}

    async def create_room(settings, room, metadata):
        created[room] = {"agentName": settings.agent_name, "metadata": json.loads(metadata)}

    monkeypatch.setattr(server, "create_room", create_room)
    return created
