"""Synthetic, repeatable backend benchmark with Ollama and an isolated Chroma DB."""

import argparse
import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import agent.core as core
import agent.tools as agent_tools
import server
from agent.memory import Memory


FACTS = [
    ("Project Nacre uses port 8128.", "Nacre", "8128"),
    ("Le projet Saphir utilise le port 7443.", "Saphir", "7443"),
    ("Project Orion badge color is turquoise.", "Orion", "turquoise"),
    ("Le projet Azur utilise PostgreSQL.", "Azur", "PostgreSQL"),
    ("Project Birch deploys on Tuesday.", "Birch", "Tuesday"),
    ("Le projet Lune utilise Redis.", "Lune", "Redis"),
]


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(len(ordered) * fraction) - 1))]


def exchange(ws, prompt, request_id):
    started = time.perf_counter()
    ws.send_json({"message": prompt, "request_id": request_id})
    sent = time.perf_counter() - started
    answer, tools = "", []
    from scripts.ws_probe import collect
    for event, elapsed in collect(ws, [request_id], barrier=True):
        assert event.get("request_id") == request_id, event
        if event["type"] == "text":
            answer += event.get("content", "")
        elif event["type"] == "tool":
            tools.append(event.get("name"))
        elif event["type"] in {"done", "error", "needs_input"}:
            answer += event.get("response", "")
            return {"status": event["type"], "reason": event.get("reason"),
                    "answer": answer.strip(), "tools": tools,
                    "latency_ms": round((sent + elapsed) * 1000, 1)}


def main(turns: int, report_path: Path):
    with tempfile.TemporaryDirectory(prefix="my_ai_phase3_benchmark_", ignore_cleanup_errors=True) as temp:
        root = Path(temp)
        memory = Memory(str(root / "db"))
        for statement, _, _ in FACTS:
            memory.add_user_fact(statement)
        queries = []
        for _, name, expected in FACTS:
            queries.extend([
                (f"What is the fact about project {name}?", expected),
                (f"Quel est le fait concernant le projet {name} ?", expected),
            ])
        recall = []
        for query, expected in queries:
            results = memory.search_knowledge(query, n=1, session_id="benchmark")
            recall.append({"query": query, "expected": expected, "hit": bool(results and expected in results[0])})

        for index in range(turns + 2):
            (root / f"fact-{index:02d}.txt").write_text(f"CODE-{index:02d}\n", encoding="utf-8")
        core._shared_memory = memory
        agents = []
        real_class = core.CodingAgent
        def make_agent():
            agent = real_class()
            agents.append(agent)
            return agent

        headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
        results = []
        previous_cwd = os.getcwd()
        os.chdir(temp)
        with patch.object(agent_tools, "PROJECT_ROOT", os.path.realpath(temp)), \
             patch.object(server, "CodingAgent", make_agent), \
             TestClient(server.app) as client:
            with client.websocket_connect("/ws", headers=headers) as a, \
                 client.websocket_connect("/ws", headers=headers) as b:
                for index in range(turns):
                    connection = index % 2
                    ws = a if connection == 0 else b
                    item = exchange(ws, f"Read fact-{index:02d}.txt and reply with its code only.",
                                    f"turn-{index:02d}")
                    item["connection"] = connection
                    item["expected_code"] = f"CODE-{index:02d}"
                    item["correct"] = item["expected_code"] in item["answer"]
                    item["model_metrics"] = agents[connection].get_last_timings()
                    results.append(item)
                    report_path.parent.mkdir(parents=True, exist_ok=True)
                    report_path.write_text(json.dumps({"completed_turns": len(results),
                                                       "requests": results}, indent=2, ensure_ascii=False),
                                           encoding="utf-8")
                    print("TURN", index, item["status"], item["tools"], item["answer"][:70],
                          item["latency_ms"], flush=True)
        os.chdir(previous_cwd)
        latencies = [item["latency_ms"] for item in results]
        report = {
            "turns": turns,
            "connections": len(agents),
            "correct_answers": sum(item["correct"] for item in results),
            "tool_reads": sum("read_file" in item["tools"] for item in results),
            "retrieval_hits": sum(item["hit"] for item in recall),
            "retrieval_queries": len(recall),
            "latency_median_ms": statistics.median(latencies),
            "latency_p95_ms": percentile(latencies, 0.95),
            "truncated_messages": sum(item["model_metrics"].get("truncated_messages", 0) for item in results),
            "prompt_eval_tokens_observed": sum(item["model_metrics"].get("prompt_eval_count", 0) for item in results),
            "estimated_prompt_tokens": sum(item["model_metrics"].get("estimated_prompt_tokens", 0) for item in results),
            "retrieval": recall,
            "requests": results,
        }
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print("SUMMARY", json.dumps({key: value for key, value in report.items()
                                     if key not in {"retrieval", "requests"}}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--turns", type=int, default=30)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    main(args.turns, args.report)
