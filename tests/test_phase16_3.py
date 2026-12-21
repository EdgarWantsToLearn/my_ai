import subprocess
from unittest.mock import patch, Mock
import pytest
from starlette.websockets import WebSocketDisconnect
from agent import tools
import server
from test_server import _make_client, FakeAgent


@pytest.mark.parametrize("stop", [0, 1, None])
def test_bounded_cleanup(stop, monkeypatch):
    monkeypatch.setattr(tools, "_DOCKER_AVAILABLE", True)
    timeout = subprocess.TimeoutExpired("docker", 10)
    with patch.object(subprocess, "run", side_effect=[timeout, timeout if stop is None else Mock(returncode=stop)]) as run:
        result = tools.run_code("print(1)")
    start, kill = run.call_args_list
    args = start.args[0]
    assert kill.args[0] == ["docker", "kill", args[args.index("--name")+1]]
    assert kill.kwargs["timeout"] == 5
    assert not result["success"] and ("unconfirmed" in result["output"]) == (stop != 0)


def test_transport_and_logs(monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(server, "SERVER_HOST", "0.0.0.0")
    monkeypatch.setattr(server, "WS_SHARED_TOKEN", "secret"*8)
    monkeypatch.setattr(server, "CodingAgent", FakeAgent)
    headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": "secret"*8}
    client = _make_client()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers=headers):
            pytest.fail("plaintext accepted")
    with client.websocket_connect("wss://testserver/ws", headers=headers) as ws:
        ws.send_json(dict(message="private-text", request_id="private-id"))
        for _ in range(3):
            event = ws.receive_json()
        assert event["request_id"] == "private-id" and event["type"] == "done"
    assert server.log_id("private-id") in caplog.text
    assert not any(v in caplog.text for v in ("private-id", "private-text", "secret"*8))
