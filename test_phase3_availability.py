import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

import server
from agent.memory import Memory, MemoryUnavailableError


def test_memory_search_failure_is_not_an_empty_result():
    memory = Memory.__new__(Memory)
    memory.conversations = MagicMock()
    memory.conversations.query.side_effect = OSError("disk offline")
    try:
        memory.search_conversations("remember this", session_id="A")
    except MemoryUnavailableError as exc:
        assert isinstance(exc.__cause__, OSError)
    else:
        raise AssertionError("Storage failure was returned as an empty search")


def _ready_with(models=None, failed=False, memory_ok=True):
    client = MagicMock()
    if failed:
        client.get = AsyncMock(side_effect=httpx.ConnectError("offline"))
    else:
        response = MagicMock()
        response.json.return_value = {"models": [{"name": name} for name in models or []]}
        client.get = AsyncMock(return_value=response)
    with patch.object(server, "_memory_ready", side_effect=None if memory_ok else OSError("disk offline")), \
         patch("agent.core._get_http_client", return_value=client):
        return asyncio.run(server.ready())


def test_readiness_distinguishes_service_model_and_recovery():
    unavailable = _ready_with(failed=True)
    assert unavailable.status_code == 503
    assert json.loads(unavailable.body)["dependencies"]["ollama"] == "unavailable"

    no_memory = _ready_with(models=[server.MODEL_SMART, server.OLLAMA_EMBED_MODEL], memory_ok=False)
    assert no_memory.status_code == 503
    assert json.loads(no_memory.body)["dependencies"]["memory"] == "unavailable"

    missing = _ready_with(models=[server.MODEL_SMART])
    assert missing.status_code == 503
    assert json.loads(missing.body)["dependencies"]["models"] == "missing"

    restored = _ready_with(models=[server.MODEL_SMART, server.OLLAMA_EMBED_MODEL + ":latest"])
    assert restored.status_code == 200
    assert json.loads(restored.body)["status"] == "ready"
