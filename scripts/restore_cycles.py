"""Exercise backup/restore and the real GPU backend on disposable data only."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def seed(path):
    from agent.memory import Memory
    m = Memory(str(path))
    m.add_user_fact("Orion uses port 7101")
    m.correct_user_fact("Orion uses port 9402, not 7101")
    key = m.add_user_fact("Lyra uses port 7766")
    assert m.forget_user_fact(key)
    m.save_exchange("Private badge Vega", "Vega badge PX-225", "A")
    m.save_correction("Vega color", "blue", "green", "A")
    m.documents.publish("guide.txt", ["Nacre uses port 9347"])
    m.client.close()


def ask(client, headers, name, expected):
    with client.websocket_connect("/ws", headers=headers) as ws:
        ws.send_json({"request_id": name, "message":
                      f"What port does {name} use? Number only. If unknown reply UNKNOWN."})
        answer = ""
        from scripts.ws_probe import collect
        for event, elapsed in collect(ws, [name], barrier=True):
            assert event["request_id"] == name
            assert event["type"] not in {"error", "needs_input", "tool"}, event
            if event["type"] == "text":
                answer += event["content"]
            if event["type"] == "done":
                assert event["reason"] == "done"
                value = (answer or event["response"]).strip()
                assert value == expected, (name, value)
                return value


def check(path):
    from fastapi.testclient import TestClient
    from agent import core, tools
    from config import MODEL_SMART, OLLAMA_BASE_URL
    from scripts.backend_integration import check_gpu
    import server

    tools.PROJECT_ROOT = str(path.parent.resolve())
    m = core._shared_memory = core.Memory(str(path))
    assert [r["content"] for r in m.list_user_facts()] == ["Orion uses port 9402"]
    assert m.knowledge.count() == 2 and m.corrections.count() == m.conversations.count() == 1
    assert "PX-225" in m.search_conversations("Vega badge", session_id="A")[0]
    assert not m.search_conversations("Vega badge", session_id="B")
    assert "green" in m.search_corrections("Vega color", session_id="A")[0]
    assert not m.search_corrections("Vega color", session_id="B")
    assert "9347" in m.search_knowledge("Nacre port")[0]
    headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
    with TestClient(server.app) as client:
        replies = [ask(client, headers, name, value) for name, value in
                   [("Orion", "9402"), ("Nacre", "9347"), ("Lyra", "UNKNOWN")]]
        models = requests.get(OLLAMA_BASE_URL.rstrip("/") + "/api/ps", timeout=5).json()["models"]
        model = next(row for row in models if row["name"] == MODEL_SMART)
        check_gpu(model)
        print("verified", *replies, MODEL_SMART, model["size_vram"], model["size"], flush=True)
    m.client.close()


def cycle():
    import backup
    with tempfile.TemporaryDirectory(prefix="gnosis_restore_") as folder:
        path = Path(folder) / "db"
        backup.DB_PATH = str(path)
        backup.BACKUP_DIR = str(path.parent / "copies")
        def child(action):
            subprocess.run([sys.executable, __file__, action, str(path)], cwd=ROOT,
                           check=True, timeout=120)
        child("--seed")
        assert backup.create_backup()
        marker = path / "after_backup"
        marker.touch()
        assert backup.restore_backup() and not marker.exists()
        child("--check")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so validation is active")
    if len(sys.argv) == 3 and sys.argv[1] in {"--seed", "--check"}:
        target = Path(sys.argv[2]).resolve()
        if target.name != "db" or not target.parent.name.startswith("gnosis_restore_"):
            raise ValueError("Expected disposable database")
        (seed if sys.argv[1] == "--seed" else check)(target)
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--cycles", type=int, default=20)
        options = parser.parse_args()
        if options.cycles <= 0:
            parser.error("Expected positive cycle count")
        for i in range(options.cycles):
            start = time.monotonic()
            cycle()
            print(f"PASS {i + 1}/{options.cycles} {time.monotonic()-start:.2f}s", flush=True)
