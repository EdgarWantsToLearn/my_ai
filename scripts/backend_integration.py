"""Local integration gate: requires running Ollama with both configured models."""

import sys
import os
import time
import tempfile
import subprocess
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import MODEL_FAST, MODEL_SMART, OLLAMA_BASE_URL, OLLAMA_EMBED_MODEL, OLLAMA_OPTIONS


def check_reply(answer, event):
    final = event.get("response") or ""
    if (event["type"] != "done" or (answer or final).strip() != "5"
            or (final and final.strip() != "5")):
        raise RuntimeError("Unexpected arithmetic reply")


def check_gpu(model):
    total = model.get("size", 0)
    used = model.get("size_vram", 0)
    if total <= 0 or used < total * 0.95:
        raise RuntimeError("Expected at least 95% GPU residency")


def check_backend(temp: str) -> None:
    from fastapi.testclient import TestClient
    import agent.core as core
    import server
    from agent.memory import Memory

    import agent.tools as tools
    tools.PROJECT_ROOT = os.path.realpath(temp)
    core._shared_memory = Memory(str(Path(temp) / "chroma_db"))
    headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
    with TestClient(server.app) as client:
        ready = client.get("/ready")
        until = time.monotonic() + 60
        while ready.status_code == 503 and time.monotonic() < until:
            time.sleep(.5)
            ready = client.get("/ready")
        assert ready.status_code == 200, ready.json()
        print("READY", ready.json()["status"], flush=True)
        with client.websocket_connect("/ws", headers=headers) as ws:
            ws.send_json({"message": "What is 2 + 3? Reply with the number only.",
                          "request_id": "integration-check"})
            answer = ""
            from scripts.ws_probe import collect
            for event, elapsed in collect(ws, ["integration-check"], barrier=True):
                assert event.get("request_id") == "integration-check", event
                if event["type"] == "tool":
                    raise RuntimeError("Unexpected tool for arithmetic")
                if event["type"] == "text":
                    answer += event["content"]
                if event["type"] in {"done", "error", "needs_input"}:
                    break
            check_reply(answer, event)
            print("BACKEND_REPLY", (answer or event["response"]).strip(), flush=True)


def main() -> None:
    base = OLLAMA_BASE_URL.rstrip("/")
    response = requests.get(base + "/api/tags", timeout=5)
    response.raise_for_status()
    installed = {item["name"] for item in response.json()["models"]}
    installed |= {name.removesuffix(":latest") for name in installed}
    missing = {MODEL_FAST, MODEL_SMART, OLLAMA_EMBED_MODEL} - installed
    if missing:
        raise RuntimeError(f"Required Ollama models are missing: {sorted(missing)}")

    warm = requests.post(base + "/api/generate", json={"model": MODEL_SMART,
        "prompt": "Reply READY", "stream": False,
        "options": {**OLLAMA_OPTIONS, "num_predict": 8}}, timeout=300)
    warm.raise_for_status()
    embedding = requests.post(base + "/api/embed", json={
        "model": OLLAMA_EMBED_MODEL, "input": "backend integration check"}, timeout=300)
    embedding.raise_for_status()
    assert embedding.json()["embeddings"]

    # The child process releases Chroma's mmap handles before Windows removes the database.
    with tempfile.TemporaryDirectory(prefix="my_ai_integration_") as temp:
        subprocess.run([sys.executable, __file__, "--child", temp], check=True, timeout=150)
    active = requests.get(base + "/api/ps", timeout=10).json()["models"]
    model = next((item for item in active if item["name"] == MODEL_SMART), None)
    if model is None:
        raise RuntimeError("Configured model was not loaded by the backend")
    check_gpu(model)
    print("MODEL", model["name"], "GPU_BYTES", model.get("size_vram", 0), "TOTAL_BYTES", model["size"])

    subprocess.run([sys.executable, "-m", "pytest", "-q", "-ra", "-m", "ollama",
                    "--junitxml=" + str(Path.cwd() / "ollama-results.xml")],
                   cwd=Path(__file__).resolve().parents[1], check=True, timeout=600)
    from scripts.backend_ci import require_complete
    require_complete("ollama-results.xml")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        check_backend(sys.argv[2])
    else:
        main()
