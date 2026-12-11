import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import server


class FakeAgent:
    def __init__(self):
        self._needs_input = True

    def reset(self):
        return None

    async def memory_stats(self):
        return {"conversations": 1, "knowledge_chunks": 2, "corrections": 3}

    async def run_task(self, user_text, on_tool_result=None, on_text_chunk=None):
        if user_text == "need":
            return SimpleNamespace(
                reason="needs_input",
                question="Please clarify",
                response="",
                was_streamed=False,
            )
        if on_text_chunk is not None:
            on_text_chunk("hello")
        if on_tool_result is not None:
            on_tool_result("read_file", {"success": True, "content": "x"})
        return SimpleNamespace(reason="done", response="hello", was_streamed=True, question="")

    async def continue_with(self, user_text, on_tool_result=None, on_text_chunk=None):
        return SimpleNamespace(reason="done", response="thanks", was_streamed=False, question="")


class SlowResetAgent(FakeAgent):
    async def run_task(self, user_text, on_tool_result=None, on_text_chunk=None):
        await asyncio.sleep(0.5)
        if on_text_chunk is not None:
            on_text_chunk("late")
        return SimpleNamespace(reason="done", response="should_not_arrive", was_streamed=False, question="")


async def _noop_warm_ollama():
    return None


def _make_client():
    return TestClient(server.app)


def test_ws_done_flow():
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_text('{"message":"hello"}')
            frames = [ws.receive_json(), ws.receive_json(), ws.receive_json()]

    assert frames[0]["type"] == "text"
    assert frames[1]["type"] == "tool"
    assert frames[2]["type"] == "done"


def test_ws_needs_input_then_continue():
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_text('{"message":"need"}')
            first = ws.receive_json()
            assert first["type"] == "needs_input"

            ws.send_text('{"message":"answer"}')
            second = ws.receive_json()
            assert second["type"] == "done"


def test_ws_reset_and_stats_commands():
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_text('{"command":"reset"}')
            reset_frame = ws.receive_json()
            assert reset_frame["type"] == "info"

            ws.send_text('{"command":"stats"}')
            stats_frame = ws.receive_json()
            assert stats_frame["type"] == "stats"
            assert stats_frame["data"]["knowledge_chunks"] == 2


def test_ws_reset_cancels_active_task_and_returns_info():
    with patch.object(server, "CodingAgent", SlowResetAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_text('{"message":"slow"}')
            ws.send_text('{"command":"reset"}')

            frame = ws.receive_json()
            assert frame["type"] == "info"
            assert "reset" in frame["message"].lower()


@pytest.mark.parametrize("token", [None, "incorrect-token"])
def test_ws_rejects_invalid_token_when_configured(token):
    origin = "http://localhost:3000"
    headers = {"origin": origin}
    if token is not None:
        headers["x-agent-token"] = token

    with patch.object(server, "WS_SHARED_TOKEN", "secret-token"), patch.object(server, "CORS_ALLOWED_ORIGINS", [origin]):
        with pytest.raises(WebSocketDisconnect) as closed:
            with _make_client().websocket_connect("/ws", headers=headers):
                pytest.fail("The server accepted an unauthenticated WebSocket")

    assert closed.value.code == 1008
    assert closed.value.reason == "Invalid authentication token"


def test_ws_accepts_query_token_when_configured():
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "WS_SHARED_TOKEN", "secret-token"), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws?token=secret-token") as ws:
            ws.send_text('{"message":"hello"}')
            frames = [ws.receive_json(), ws.receive_json(), ws.receive_json()]

    assert frames[0]["type"] == "text"
    assert frames[1]["type"] == "tool"
    assert frames[2]["type"] == "done"


def test_startup_warmup_uses_gpu_options():
    from unittest.mock import AsyncMock

    client = SimpleNamespace(post=AsyncMock())
    defaults = {"num_gpu": 99, "main_gpu": 0}
    with patch("agent.core._get_http_client", return_value=client), patch.object(server, "OLLAMA_OPTIONS", defaults):
        asyncio.run(server._warm_ollama())

    client.post.assert_awaited_once()
    assert client.post.call_args.kwargs["json"]["options"] == {
        "num_gpu": 99, "main_gpu": 0, "num_predict": 1,
    }
