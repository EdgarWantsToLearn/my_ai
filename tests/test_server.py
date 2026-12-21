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


@pytest.mark.parametrize("raw", ['[]', '{"message": 17}', '{"command": {}}', '{"message": ""}'])
def test_invalid_frame_is_recoverable(raw):
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_text(raw)
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["reason"] == "invalid_frame"
            ws.send_json({"message": "hello", "request_id": "next-1"})
            frames = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
            assert frames[-1]["type"] == "done"
            assert all(frame["request_id"] == "next-1" for frame in frames)


def test_agent_exception_returns_public_error_without_secret():
    class BrokenAgent(FakeAgent):
        async def run_task(self, *args, **kwargs):
            raise RuntimeError("secret-internal-value")
    with patch.object(server, "CodingAgent", BrokenAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_json({"message": "break", "request_id": "failure-1"})
            error = ws.receive_json()
            assert error["type"] == "error" and error["request_id"] == "failure-1"
            assert "secret-internal-value" not in str(error)


def test_queue_overload_rejects_new_request_without_dropping_oldest(caplog):
    with patch.object(server, "CodingAgent", SlowResetAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_MAX_PENDING_FRAMES", 1), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_json({"message": "slow", "request_id": "running"})
            ws.send_json({"message": "queued", "request_id": "queued"})
            ws.send_json({"message": "rejected", "request_id": "rejected"})
            seen = []
            while len(seen) < 3:
                event = ws.receive_json()
                if event["type"] in {"done", "error"}:
                    seen.append(event)
            assert any(event["type"] == "error" and event["request_id"] == "rejected"
                       and event["reason"] == "overloaded" for event in seen)
            assert any(event["type"] == "done" and event["request_id"] == "queued" for event in seen)
    assert f"request_id={server.log_id('rejected')} reason=overloaded"  in caplog.text


def test_output_limit_is_terminal_and_connection_recovers():
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_MAX_OUTPUT_BYTES", 1), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_json({"message": "hello", "request_id": "large-1"})
            first = ws.receive_json()
            assert first["type"] == "error" and first["reason"] == "output_limit"
            assert first["request_id"] == "large-1"
            ws.send_json({"command": "stats"})
            assert ws.receive_json()["type"] == "stats"


def test_timeout_has_request_id_and_connection_recovers(caplog):
    class SometimesSlow(FakeAgent):
        async def run_task(self, user_text, on_tool_result=None, on_text_chunk=None):
            if user_text == "slow":
                await asyncio.sleep(.2)
            return await super().run_task(user_text, on_tool_result, on_text_chunk)
    with patch.object(server, "CodingAgent", SometimesSlow), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_REQUEST_TIMEOUT_SECONDS", .05), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws") as ws:
            ws.send_json({"message": "slow", "request_id": "slow-1"})
            first = ws.receive_json()
            assert first["type"] == "error" and first["reason"] == "timeout"
            assert first["request_id"] == "slow-1"
            ws.send_json({"message": "hello", "request_id": "fast-2"})
            frames = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
            assert frames[-1]["type"] == "done" and frames[-1]["request_id"] == "fast-2"
    assert f"ws_request_timeout request_id={server.log_id('slow-1')}"  in caplog.text


def test_two_connections_do_not_generate_concurrently():
    state = {"active": 0, "peak": 0}
    class CountingAgent(FakeAgent):
        async def run_task(self, user_text, on_tool_result=None, on_text_chunk=None):
            from agent.runtime import generate
            return await generate(self.generate_one)

        async def generate_one(self):
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            await asyncio.sleep(.1)
            state["active"] -= 1
            return SimpleNamespace(reason="done", response="ok", was_streamed=False, question="")
    with patch.object(server, "CodingAgent", CountingAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client() as client:
            with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
                a.send_json({"message": "one", "request_id": "A"})
                b.send_json({"message": "two", "request_id": "B"})
                assert a.receive_json()["type"] == "done"
                assert b.receive_json()["type"] == "done"
    assert state["peak"] == 1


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


def test_ws_accepts_header_token_when_configured():
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(server, "WS_SHARED_TOKEN", "secret-token"), patch.object(server, "ALLOW_MISSING_ORIGIN", True), patch.object(server, "_warm_ollama", _noop_warm_ollama):
        with _make_client().websocket_connect("/ws", headers={"x-agent-token": "secret-token"}) as ws:
            ws.send_text('{"message":"hello"}')
            frames = [ws.receive_json(), ws.receive_json(), ws.receive_json()]

    assert frames[0]["type"] == "text"
    assert frames[1]["type"] == "tool"
    assert frames[2]["type"] == "done"


def test_startup_warmup_uses_gpu_options():
    from unittest.mock import AsyncMock

    from unittest.mock import MagicMock
    response = MagicMock()
    response.json.return_value = {"done": True, "message": {"content": "hi"}}
    client = SimpleNamespace(post=AsyncMock(return_value=response))
    defaults = {"num_gpu": 99, "main_gpu": 0}
    with patch("agent.core._get_http_client", return_value=client), patch.object(server, "OLLAMA_OPTIONS", defaults):
        asyncio.run(server._warm_ollama())

    client.post.assert_awaited_once()
    assert client.post.call_args.kwargs["json"]["options"] == {
        "num_gpu": 99, "main_gpu": 0, "num_predict": 1,
    }
