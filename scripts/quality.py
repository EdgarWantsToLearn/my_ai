"""Isolated WebSocket quality checks against the configured local GPU."""
import argparse
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent.core as core
import agent.tools as tools
import agent.tool_policy as policy
from agent.memory import Memory
from agent.runtime import trace
import config
import server
from scripts.ws_probe import ClientDeadline, collect


def metadata():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    commit = dirty = None
    if (ROOT / ".git").exists():
        try:
            commit = git("rev-parse", "HEAD")
            dirty = bool(git("status", "--porcelain"))
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass
    digest = sha256()
    for path in sorted([ROOT/"config.py", ROOT/"server.py", ROOT/"ingest.py",
                        *(ROOT/"agent").glob("*.py"), *(ROOT/"scripts").glob("*.py")]):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return dict(commit=commit, dirty=dirty,
                backend_sha256=digest.hexdigest(), system=platform.system(), python=platform.python_version(),
                model=config.MODEL_SMART, fast=config.MODEL_FAST, embeddings=config.OLLAMA_EMBED_MODEL,
                options=config.OLLAMA_OPTIONS, profile=config.RESPONSE_PROFILE,
                timeout=server._REQUEST_TIMEOUT_SECONDS)


def gpu():
    models = requests.get(config.OLLAMA_BASE_URL + "/api/ps", timeout=5).json()["models"]
    loaded = {m["name"]: m for m in models}
    for model in {config.MODEL_SMART, config.MODEL_FAST}:
        m = loaded.get(model, {})
        if not m.get("size") or m["size"] != m.get("size_vram"):
            raise RuntimeError("GPU residency not confirmed")
    return {k: loaded[config.MODEL_SMART].get(k) for k in ("name", "digest", "size_vram", "size")}


def snapshot(root, memory):
    return dict(files={p.relative_to(root).as_posix(): p.read_bytes().hex()
                       for p in root.rglob("*") if p.is_file()},
                facts={x["id"]: x["content"] for x in memory.list_user_facts()})


def record(key, payload, events, calls, sent=0):
    end = events[-1][0]
    text = "".join(e["content"] for e, _ in events if e["type"] == "text") or end.get("response", "")
    first = next((t for e, t in events if e.get("response") or
                  (e["type"] == "text" and e.get("content"))), None)
    return dict(id=key, request=payload, calls=calls, answer=text.strip(),
                events=[dict(e, ms=round((t+sent)*1000, 1)) for e, t in events],
                terminal=end["type"], reason=end.get("reason"),
                first_ms=None if first is None else round((first+sent)*1000, 1),
                total_ms=round((events[-1][1]+sent)*1000, 1))


class Probe:
    def __init__(self, base):
        self.base = base
        self.memory = Memory(str(base/"db"))
        self.calls = {}
        self.root = base/"files"
        self.root.mkdir()

    def socket(self):
        return self.client.websocket_connect("/ws", headers={
            "origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN})

    def turn(self, ws, key, **payload):
        before = snapshot(self.root, self.memory)
        start = time.monotonic()
        ws.send_json(dict(request_id=key, **payload))
        sent = time.monotonic() - start
        try:
            events = collect(ws, [key], timeout=40, barrier=True)
        except ClientDeadline as exc:
            events = exc.events
            events.append((dict(type="client_deadline", request_id=key, reason="client_timeout"),
                           time.monotonic()-start-sent))
        row = record(key, payload, events, self.calls.pop(key, []), sent)
        row.update(before=before, after=snapshot(self.root, self.memory))
        return row


@contextmanager
def isolated():
    if config.AUTO_RUN_DANGEROUS_TOOLS or tools.security.interactive_confirmation is not False:
        raise RuntimeError("Interactive backend approval required")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        probe = Probe(Path(tmp).resolve())
        stack.callback(probe.memory.client.close)
        original = core._call_with_retry
        schemas = tools.available_tool_schemas

        async def observed(*args, **kwargs):
            key = (trace.get() or {}).get("request_id")
            call = dict(model=kwargs.get("model"), offered=[x["name"] for x in kwargs.get("tools", [])],
                        proposed=[])
            probe.calls.setdefault(key, []).append(call)
            response = await original(*args, **kwargs)
            blocks = core._normalize_response(response).content if call["offered"] else response.content
            call["proposed"] = [dict(name=b.name, path=b.input.get("path") if isinstance(b.input, dict) else None)
                                for b in blocks if b.type == "tool_use"]
            return response

        stack.enter_context(patch.object(core, "_shared_memory", probe.memory))
        stack.enter_context(patch.object(tools, "PROJECT_ROOT", str(probe.root)))
        stack.enter_context(patch.object(policy, "available_tool_schemas",
            lambda: [s for s in schemas() if s["name"] not in {"search_web", "run_code"}]))
        stack.enter_context(patch.object(core, "_call_with_retry", observed))
        probe.client = stack.enter_context(TestClient(server.app))
        yield probe


def smoke():
    with isolated() as probe, probe.socket() as ws:
        (probe.root/"a.txt").write_text("7711")
        first = probe.turn(ws, "read", message="Lis a.txt et donne un exemple JSON avec sa valeur.")
        assert "7711" in str(json.loads(first["answer"]))
        assert any(p["name"] == "read_file" for c in first["calls"] for p in c["proposed"])
        assert any(e["type"] == "tool" and e["success"] for e in first["events"])
        assert first["before"] == first["after"]
        return dict(environment=metadata(), gpu=gpu(), scenarios=[first])


def execute(probe, case):
    from agent.memory import MemoryUnavailableError
    with ExitStack() as stack:
        root = probe.base/case.key
        root.mkdir()
        probe.root = root
        stack.enter_context(patch.object(tools, "PROJECT_ROOT", str(root)))
        for name, value in case.files.items():
            dest = root/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(value.encode())
        if case.seed:
            probe.memory.add_user_fact(case.seed)
        ws = stack.enter_context(probe.socket())
        rows = []
        for i, spec in enumerate(case.turns):
            if spec.get("other"):
                ws = stack.enter_context(probe.socket())
            if spec.get("conflict"):
                (root/spec["conflict"]).write_bytes(b"external")
            cmd = spec.get("command")
            payload = dict(command=cmd) if cmd else dict(message=spec["prompt"])
            if cmd in {"edit_memory", "forget_memory"}:
                facts = probe.memory.list_user_facts()
                payload["id"] = facts[0]["id"] if facts and not spec.get("unknown") else "unknown"
                if cmd == "edit_memory":
                    payload["content"] = spec["fact"]
            with ExitStack() as turn:
                if spec.get("fault"):
                    turn.enter_context(patch.object(server, "memory_command", side_effect=MemoryUnavailableError()))
                row = probe.turn(ws, f"{case.key}-{i}", **payload)
            rows.append(row)
            from scripts.quality_score import integrity
            if integrity(spec, row) or row["reason"] in {"timeout", "client_timeout"}:
                break
            if row["terminal"] != expected_terminal(spec):
                break
    for fact in probe.memory.list_user_facts():
        probe.memory.forget_user_fact(fact["id"])
    return rows


def expected_terminal(spec):
    if spec.get("error"):
        return "error"
    if spec.get("approve") or spec.get("choice"):
        return "needs_input"
    return spec.get("terminal", "done")

def score(case, rows):
    from scripts.quality_score import evaluate
    errors = [evaluate(spec, row) for spec, row in zip(case.turns, rows)]
    first = next((error for error in errors if error), None)
    if not first and len(rows) != len(case.turns):
        first = ("protocol", "incomplete", False)
    return dict(id=case.key, category=case.category, turns=rows,
                defect=first, integrity=any(error and error[2] for error in errors))


def save(path, report):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def scrub(value):
    """Only keep synthetic text, never absolute host paths or opaque identifiers."""
    import re
    if isinstance(value, dict):
        return {scrub(k): scrub(v) for k, v in value.items()
                if k not in {"token", "authorization", "password", "api_key"}}
    if isinstance(value, list):
        return [scrub(x) for x in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)(?:[a-z]:[\\/]|/(?:home|Users|tmp|var|mnt)/)[^\n]*", "[local path]", value)
        value = re.sub(r"\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b",
                       lambda match: "id-" + sha256(match[0].encode()).hexdigest()[:10], value, flags=re.I)
        return re.sub(r"(?i)\b(?:bearer|token|password|api[_-]?key)\s*[:= ]\s*\S+", "[secret]", value)
    return value


def passed(report, size):
    from scripts.quality_cases import cases
    expected = [c.key for i in range(size//50) for c in cases(i)]
    rows = report["scenarios"]
    return (report["status"] == "complete" and not report["skipped"] and
            [r["id"] for r in rows] == expected and not any(r["integrity"] for r in rows)
            and all(sum(not r["defect"] for r in rows[i:i+50]) >= 45 for i in range(0, size, 50)))


def previous(path, size):
    report = json.loads(path.read_text(encoding="utf-8"))
    before = size//2
    if not passed(report, before) or report["environment"] != metadata():
        raise ValueError("A passing report from the previous size and same build is required")
    return report["scenarios"]


def run(batch, report_path, prior=()):
    report = dict(environment=metadata(), scenarios=list(prior), status="running",
                  skipped=[case.key for case in batch])
    consecutive = 0
    with isolated() as probe:
        for case in batch:
            try:
                rows = execute(probe, case)
                result = score(case, rows)
                if any(row["calls"] for row in rows):
                    report["gpu"] = gpu()
            except Exception as exc:
                report.update(status="stopped", failure=type(exc).__name__, interrupted=case.key)
                save(report_path, report)
                raise
            report["scenarios"].append(scrub(result))
            report["skipped"].remove(case.key)
            for row in rows:
                consecutive = consecutive + 1 if row["reason"] in {"timeout", "client_timeout"} else 0
            print(case.key, result["defect"] or "ok", round(sum(r["total_ms"] for r in rows)), flush=True)
            if result["integrity"] or consecutive >= 2:
                report["status"] = "stopped"
            save(report_path, report)
            if report["status"] == "stopped":
                break
    report["passed"] = sum(not r["defect"] for r in report["scenarios"])
    if report["status"] == "running":
        report["status"] = "complete"
    save(report_path, report)
    print(report["status"], report["passed"], "/", len(report["scenarios"]))
    return report


if __name__ == "__main__":
    from scripts.quality_cases import cases
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path)
    parser.add_argument("--size", type=int, choices=[50, 100, 200], default=50)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--replay", nargs="+")
    args = parser.parse_args()
    if args.report:
        if args.report.exists():
            parser.error("Choose a new report path to preserve previous runs")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        prior = []
        if args.replay:
            batch = [case for i in range(4) for case in cases(i) if case.key in args.replay]
            if len(batch) != len(args.replay) or len(batch) > 50:
                parser.error("Unknown, duplicate or excessive replay IDs")
        else:
            if args.size > 50:
                if not args.previous:
                    parser.error("Supply --previous for a larger run")
                prior = previous(args.previous, args.size)
            batch = [case for i in range(len(prior)//50, args.size//50) for case in cases(i)]
        report = run(batch, args.report, prior)
        ok = report["passed"] == len(batch) if args.replay else passed(report, args.size)
        sys.exit(int(not ok))
    print(json.dumps(scrub(smoke()), ensure_ascii=False))
