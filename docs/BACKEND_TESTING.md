# Backend verification

Run commands from the repository root. Install the backend dependencies first.

```powershell
python -m pip install -r requirements.txt -c constraints-tested.txt
```

```powershell
python -m pytest -q -ra -m "not (ollama or optional)"
```

For the local integration gate, start Ollama and install the configured chat
and embedding models, then run:

```powershell
python scripts/backend_integration.py
```

This command fails if Ollama or either required model is missing. It warms both
models, sends a WebSocket message through the backend against an isolated Chroma
database, checks the reply, reports the active model's GPU residency, and runs
the Ollama dependent embedding and memory tests.
Run it on a machine with Ollama and at least 95% GPU residency. GitHub Actions
runs fast, offline Chroma and optional groups on Windows and Linux. For the
optional group install `llama-index-core==0.14.26` in a separate environment.
Run `python -m pytest -q -ra` for the whole suite. The manual clients
`tests/test_ws.py` and `tests/test_ws2.py` are excluded by pytest.ini.

Stop the backend before restoring a database. On Windows, an open Chroma client
can keep files locked and prevent the directory switch. The restore command
validates a staged copy and preserves the active directory if validation fails.

## Context and memory benchmark

With Ollama running, execute `python scripts/phase3_benchmark.py --report phase3-results.json`.
It uses a disposable Chroma database and 30 synthetic file reads over two WebSocket
connections. On the RTX 2070 Super, the 13 December 2026 run completed 30/30
reads and answers, with 12/12 correct top ranked bilingual memory recalls.
Median latency was 3.14 seconds and p95 was 13.64 seconds. Ten turns needed
history pruning (88 messages in total). Ollama reported 132,720 evaluated
prompt tokens across the model calls; the estimated total was 171,060. Some
tool calls return before Ollama emits a final usage packet, so the observed
count is a lower bound. These figures are measurements, not latency targets.

Existing knowledge records written before stable fragment identifiers may still
have random IDs. The new idempotent writes do not remove those older records;
review or rebuild a copy of the knowledge collection before migrating them.
