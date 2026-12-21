"""One isolated scale per invocation. Use --generate only after retrieval passes."""
import argparse
import ctypes
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.memory import Memory

DOCS = [
    "Atlas Paris uses port 7101.",
    "Atlas Lyon uses port 7102.",
    "Le service Vega utilise le port 7103.",
    "The Cedar gateway uses port 7104.",
    "Le service Orion utilise le port 7105.",
]
CASES = [
    ("What port does Atlas Paris use?", "7101"),
    ("Quel port utilise Atlas Lyon ?", "7102"),
    ("Quel port utilise Vega ?", "7103"),
    ("What port does Cedar use?", "7104"),
    ("Quel port utilise Orion ?", "7105"),
    ("Which port does Juniper use?", "7107"),
    ("Quel port utilise Juniper ?", "7107"),
    ("What port does Atlas Lyon use?", "7102"),
    ("What port does Atlas Berlin use?", None),
    ("Quel port utilise Sirius ?", None),
    ("What port does Neptune use?", None),
    ("Quel port utilise Atlas Nantes ?", None),
]


def fragments(size):
    yield from DOCS
    for i in range(size - len(DOCS) - 1):
        yield (f"Service Node-{i} uses port {10000+i}." if i % 2 else
               f"Le service Noeud-{i} utilise le port {10000+i}.")


def peak_mib():
    if sys.platform == "win32":
        counters = (ctypes.c_size_t * 12)()
        size = ctypes.sizeof(counters)
        handle = ctypes.c_void_p(-1)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, counters, size):
            raise ctypes.WinError()
        return round(counters[1], 1) / 1048576
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1048576 if sys.platform == "darwin" else 1024)


def measure(m, size):
    start = time.perf_counter()
    def monitored():
        for index, text in enumerate(fragments(size), 1):
            if index % 1000 == 0:
                print("fragments supplied", index, "elapsed", round(time.perf_counter()-start, 1),
                      "peak MiB", round(peak_mib(), 2), flush=True)
            yield text
    m.documents.publish("benchmark", monitored())
    key = m.add_user_fact("Juniper uses port 7106.")
    m.edit_user_fact(key, "Juniper uses port 7107.")
    assert m.knowledge.count() == size
    indexed = time.perf_counter()
    hits = false = 0
    for question, expected in CASES:
        results = m.search_knowledge(question + " Number only. If unknown reply UNKNOWN.", n=3)
        if expected:
            hits += bool(results and expected in results[0])
        else:
            false += bool(results)
        print(question, list(results), flush=True)
    stats = dict(size=size, index_s=round(indexed-start, 3),
                 retrieval_s=round(time.perf_counter()-indexed, 3),
                 peak_mib=round(peak_mib(), 2), top1=hits, false_recall=false)
    print(json.dumps(stats), flush=True)
    return hits == sum(bool(v) for _, v in CASES) and false == 0


def generate(m, root):
    import requests
    import agent.core as core
    import agent.tools as tools
    import server
    from config import OLLAMA_BASE_URL, MODEL_SMART
    from fastapi.testclient import TestClient
    core._shared_memory = m
    tools.PROJECT_ROOT = str(root.resolve())
    headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
    from unittest.mock import patch
    correct = raw_correct = 0
    original = core._call_with_retry
    raw = []

    async def record(*args, **kwargs):
        response = await original(*args, **kwargs)
        raw.append(core._extract_text(response).strip())
        return response

    with patch.object(core, "_call_with_retry", record), TestClient(server.app) as client:
        for i, (q, expected) in enumerate(CASES):
            with client.websocket_connect("/ws", headers=headers) as ws:
                raw.clear()
                start = time.perf_counter()
                ws.send_json(dict(request_id=f"bench{i}", message=q + " Number only. If unknown reply UNKNOWN."))
                sent = time.perf_counter() - start
                answer = ""
                from scripts.ws_probe import collect
                for event, elapsed in collect(ws, [f"bench{i}"], barrier=True):
                    if event["type"] == "text":
                        answer += event["content"]
                    elif event["type"] != "tool":
                        break
                answer = (answer or event.get("response", "")).strip()
                ok = event.get("reason") == "done" and answer == (expected or "UNKNOWN")
                assert raw, "No model call"
                raw_correct += raw[-1] == (expected or "UNKNOWN")
                correct += ok
                models = requests.get(OLLAMA_BASE_URL + "/api/ps", timeout=5).json()["models"]
                assert any(x["name"] == MODEL_SMART and x["size_vram"] == x["size"] > 0 for x in models)
                print(i, repr(raw[-1][:50]), repr(answer[:100]), ok, round(sent + elapsed, 2), flush=True)
                if i < len(CASES)-1:
                    time.sleep(3)
    print("raw", raw_correct, "backend", correct, "/", len(CASES))
    return correct == len(CASES)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("size", type=int, choices=[100, 1000, 10000])
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        memory = Memory(str(Path(tmp) / "data/db"))
        try:
            ok = measure(memory, args.size)
            if ok and args.generate:
                ok = generate(memory, Path(tmp))
        finally:
            memory.client.close()
        sys.exit(0 if ok else 1)
