import asyncio
from unittest.mock import patch
import pytest
import config
import server


@pytest.mark.parametrize("name,value", [
    ("AI_PROVIDER","other"), ("MODEL_FAST","bad name"), ("MODEL_SMART",""),
    ("OLLAMA_EMBED_MODEL",""), ("RESPONSE_PROFILE","unknown"),
    ("OLLAMA_BASE_URL","http://user:pass@localhost"), ("MAX_TOOL_CALLS_FAST",0),
    ("RAG_FETCH_PAST_FAST",-1), ("RAG_TOTAL_BUDGET_FAST",1),
    ("MAX_AUTONOMOUS_STEPS_FAST",0),
])
def test_config(monkeypatch, name, value):
    monkeypatch.setattr(config, name, value)
    with pytest.raises(ValueError):
        config.validate_config()


@pytest.mark.parametrize("key,value", [("num_ctx",512),("num_gpu",-2),("main_gpu",-1)])
def test_gpu(monkeypatch,key,value):
    monkeypatch.setitem(config.OLLAMA_OPTIONS,key,value)
    with pytest.raises(ValueError):
        config.validate_config()


def test_offline_start(monkeypatch):
    from fastapi import FastAPI
    app = FastAPI()
    async def check():
        async with server.lifespan(app):
            await asyncio.wait_for(app.state.probe_task, 3)
            assert app.state.probe["result"] == "failed"
            assert "run_code" in app.state.disabled_tools
    with patch("agent.tools._DOCKER_AVAILABLE", False), patch("server._warm_memory"), \
         patch("server._warm_ollama", side_effect=ConnectionError("offline")):
        asyncio.run(check())
