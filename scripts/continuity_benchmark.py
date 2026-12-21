"""Warm, isolated backend load probe. No stored prompts or user data."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import logging
import math
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent.core as core
import agent.tools as tools
from agent.memory import Memory
from config import OLLAMA_BASE_URL, MODEL_SMART
from scripts.ws_probe import collect
import server


def benchmark(root, memory):
    headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
    active = peak = 0
    lock = threading.Lock()
    traces = {}
    original = server.logger.info

    def observe(fmt, *args, **kwargs):
        if fmt == "ws_trace %s":
            record = json.loads(args[0])
            traces[record["request_id"]] = record
        else:
            original(fmt, *args, **kwargs)

    def wrap(fn):
        def measured(*args, **kwargs):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                return fn(*args, **kwargs)
            finally:
                with lock:
                    active -= 1
        return measured

    def turn(ws, key, prompt, expected, gate):
        gate.wait(10)
        started = time.monotonic()
        ws.send_json(dict(request_id=key, message=prompt))
        sent = time.monotonic() - started
        events = collect(ws, [key], 40, barrier=True)
        end = events[-1][0]
        answer = "".join(e.get("content", "") for e, _ in events if e["type"] == "text") or end.get("response", "")
        assert end.get("reason") == "done" and expected in answer, (key, end, answer[:80])
        first = next(t for e, t in events if e.get("response") or e["type"] == "text" and e.get("content"))
        return sent + first, sent + events[-1][1], traces[server.log_id(key)].get("gpu_wait_ms", 0)

    memory.add_user_fact("Orion uses port 6281.")
    (root / "note.txt").write_text("5836")
    prompts = [("How much is 11 + 12? Number only.", "23"),
               ("What port does Orion use? Number only.", "6281"),
               ("Read note.txt and return just the number.", "5836")]
    simple, totals = [], []
    with ExitStack() as stack:
        stack.enter_context(patch.object(core, "_shared_memory", memory))
        stack.enter_context(patch.object(tools, "PROJECT_ROOT", str(root.resolve())))
        stack.enter_context(patch.object(server.logger, "info", observe))
        for name in ("search_knowledge", "search_corrections", "search_conversations", "save_exchange"):
            stack.enter_context(patch.object(memory, name, wrap(getattr(memory, name))))
        client = stack.enter_context(TestClient(server.app))
        with client.websocket_connect("/ws", headers=headers) as ws:
            turn(ws, "warm", *prompts[0], threading.Barrier(1))
        for count in (1, 2, 4):
            peak = 0
            samples = []
            for j, (msg, expected) in enumerate(prompts):
                gate = threading.Barrier(count)
                with ExitStack() as sockets, ThreadPoolExecutor(count) as pool:
                    batch = [sockets.enter_context(client.websocket_connect("/ws", headers=headers))
                             for _ in range(count)]
                    jobs = [pool.submit(turn, ws, f"load-{count}-{j}-{i}", msg, expected, gate)
                            for i, ws in enumerate(batch)]
                    for job in jobs:
                        first, total, wait = job.result(timeout=45)
                        samples.append([round(first, 3), round(total, 3), round(wait, 1)])
                        totals.append(total)
                        if j == 0:
                            simple.append(first)
                time.sleep(2)
            models = requests.get(OLLAMA_BASE_URL + "/api/ps", timeout=5).json()["models"]
            assert any(x["name"] == MODEL_SMART and x["size_vram"] == x["size"] > 0 for x in models)
            print(count, "peak", peak, "first_s total_s gpu_wait_ms", samples, flush=True)
    median = statistics.median(simple)
    p95 = sorted(totals)[math.ceil(.95 * len(totals)) - 1]
    print("simple median", median, "total p95", p95)
    assert median <= 2 and p95 <= 30


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        memory = Memory(str(root / "data/db"))
        try:
            benchmark(root, memory)
        finally:
            memory.client.close()
