import asyncio
from unittest.mock import AsyncMock
import server
from test_phase3_availability import _ready_with


def test_fast_missing(monkeypatch):
    monkeypatch.setattr(server, "MODEL_FAST", "missing")
    assert _ready_with([server.MODEL_SMART, server.OLLAMA_EMBED_MODEL]).status_code == 503


def test_probe_recovery(monkeypatch):
    monkeypatch.setattr(server, "_warm_memory", lambda: None)
    monkeypatch.setattr(server, "_warm_ollama", AsyncMock(side_effect=[TimeoutError(), None]))
    try:
        asyncio.run(server._probe())
        assert server.app.state.probe["result"] == "failed"
        asyncio.run(server._probe())
        assert server.app.state.probe["result"] == "ok"
    finally:
        del server.app.state.probe
