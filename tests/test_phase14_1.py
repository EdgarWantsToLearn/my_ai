import asyncio
from unittest.mock import patch, MagicMock

import pytest
import server
from test_server import FakeAgent, _make_client


class FaultAgent(FakeAgent):
    def __init__(self):
        self.memory = MagicMock()
        self.memory.list_user_facts.side_effect = OSError("private")
        self.memory.receipts.status.side_effect = RuntimeError("private")

    async def memory_stats(self):
        await asyncio.sleep(3)

    async def learn_correction(self, text):
        raise server.MemoryUnavailableError("private")


@pytest.mark.parametrize("command", ["memories", "operation_status", "stats", "correct"])
def test_scoped_command(command):
    with patch.object(server, "CodingAgent", FaultAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), \
            patch.object(server, "_REQUEST_TIMEOUT_SECONDS", 0.25), _make_client().websocket_connect("/ws") as ws:
        ws.send_json(dict(command=command, correction="five", request_id="fault"))
        event = ws.receive_json()
        assert event["type"] == "error" and event.get("request_id") == "fault"
        assert event["reason"] == ("timeout" if command == "stats" else "memory_unavailable")
        assert "private" not in str(event)
        ws.send_json(dict(message="next", request_id="next"))
        assert [ws.receive_json()["type"] for _ in range(3)] == ["text", "tool", "done"]


def test_pending_command_does_not_consume_approval():
    with patch.object(server, "CodingAgent", FaultAgent), patch.object(server, "ALLOW_MISSING_ORIGIN", True), \
            _make_client().websocket_connect("/ws") as ws:
        ws.send_json(dict(message="need", request_id="first"))
        assert ws.receive_json()["type"] == "needs_input"
        ws.send_json(dict(command="memories", request_id="side"))
        assert ws.receive_json()["request_id"] == "side"
        ws.send_json(dict(message="continue", operation_id="first", request_id="resume"))
        assert ws.receive_json()["response"] == "thanks"
