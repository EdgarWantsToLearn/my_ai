from unittest.mock import patch, AsyncMock
import pytest
from starlette.websockets import WebSocketDisconnect
import config
import server
from agent.tools import security
from test_server import _make_client, FakeAgent


def test_network(monkeypatch):
    monkeypatch.setattr(config, "SERVER_HOST", "0.0.0.0")
    monkeypatch.setattr(config, "WS_SHARED_TOKEN", "")
    with pytest.raises(ValueError):
        config.validate_config()
    monkeypatch.setattr(config, "WS_SHARED_TOKEN", "a"*40)
    monkeypatch.setattr(config, "ALLOW_MISSING_ORIGIN", False)
    for origin in ["*", "https://*.test", "http://example.test", "https://example.test/path"]:
        monkeypatch.setattr(config, "CORS_ALLOWED_ORIGINS", [origin])
        with pytest.raises(ValueError):
            config.validate_config()
    monkeypatch.setattr(config, "CORS_ALLOWED_ORIGINS", ["https://example.test"])
    config.validate_config()


def test_private(caplog, capsys, monkeypatch):
    marker = "PRIVATE_63XZ"
    caplog.set_level("INFO")
    for tool in ("run_code","write_file"):
        security._log_autonomous(tool, dict(code=marker, path=marker, content=marker))
    monkeypatch.setattr(server, "WS_SHARED_TOKEN", marker)
    origin = server.CORS_ALLOWED_ORIGINS[0]
    client = _make_client()
    for path, source in [("/ws?token="+marker, origin), ("/ws","http://localhost:7123")]:
        with pytest.raises(WebSocketDisconnect) as error:
            with client.websocket_connect(path,headers={"origin":source}):
                pytest.fail("accepted")
        assert error.value.code == 1008
    assert not server._is_origin_allowed("http://localhost:7123", "localhost:8001")
    with patch.object(server, "CodingAgent", FakeAgent), patch.object(FakeAgent, "run_task", AsyncMock(side_effect=RuntimeError(marker))):
        with client.websocket_connect("/ws",headers={"origin":origin,"x-agent-token":marker}) as ws:
            ws.send_json({"message":marker})
            frame = ws.receive_json()
            assert frame["type"]=="error" and marker not in str(frame)
    assert marker not in caplog.text + str(capsys.readouterr())
