import threading
from unittest.mock import MagicMock
import pytest
import server
from scripts.ws_probe import ClientDeadline, collect
from test_server import SlowResetAgent, _make_client


def test_deadline_and_duplicate():
    release = threading.Event()
    ws = MagicMock()
    ws.receive_json.side_effect = lambda: release.wait(5)
    try:
        with pytest.raises(TimeoutError, match="deadline"):
            collect(ws, ["x"], .05)
    finally:
        release.set()
    ws.receive_json.side_effect = [dict(type="done", request_id="x")] * 2
    with pytest.raises(AssertionError, match="completed"):
        collect(ws, ["x"], 1, barrier=True)


def test_preserve_partial_event_on_timeout():
    release = threading.Event()
    ws = MagicMock()
    def stream():
        yield dict(request_id="x", type="tool", name="write_file")
        release.wait(5)
    ws.receive_json.side_effect = stream()
    try:
        with pytest.raises(ClientDeadline) as error:
            collect(ws, ["x"], .2)
        assert error.value.events[0][0]["name"] == "write_file"
    finally:
        release.set()


def test_overload_and_interrupt(monkeypatch):
    monkeypatch.setattr(server, "CodingAgent", SlowResetAgent)
    monkeypatch.setattr(server, "ALLOW_MISSING_ORIGIN", True)
    monkeypatch.setattr(server, "_MAX_PENDING_FRAMES", 1)
    with _make_client().websocket_connect("/ws") as ws:
        for key in ["active", "waiting", "extra"]:
            ws.send_json(dict(message="slow", request_id=key))
        for key in ["waiting", "active"]:
            ws.send_json(dict(command="interrupt", target_id=key, request_id="stop"+key))
        events = collect(ws, ["active", "waiting", "extra", "stopwaiting", "stopactive"], 2, barrier=True)
        assert {e["request_id"]: e.get("reason", e["type"]) for e, _ in events} == {
            "extra": "overloaded", "active": "interrupted", "waiting": "interrupted",
            "stopwaiting": "info", "stopactive": "info"}
