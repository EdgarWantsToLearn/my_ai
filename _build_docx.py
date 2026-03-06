"""
Rebuild AI_Project_Overview.docx with all features up to date.
Run: python _build_docx.py
"""
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import os
from config import MODEL

OUT = os.path.join(os.path.dirname(__file__), "AI_Project_Overview.docx")


# ── helpers ────────────────────────────────────────────────────────────────────

def heading(doc, text, level=1):
    p = doc.add_heading(text, level=level)
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    return p


def body(doc, text):
    return doc.add_paragraph(text)


def code(doc, text):
    p = doc.add_paragraph()
    p.style = "No Spacing"
    run = p.add_run(text)
    run.font.name = "Courier New"
    run.font.size = Pt(8.5)
    run.font.color.rgb = RGBColor(0x1E, 0x1E, 0x1E)
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), "F0F0F0")
    p._p.pPr.append(shading) if p._p.pPr is not None else None
    return p


def table(doc, headers, rows):
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = "Table Grid"
    hdr = t.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = h
        for run in hdr[i].paragraphs[0].runs:
            run.bold = True
    for row_data, row in zip(rows, t.rows[1:]):
        for i, val in enumerate(row_data):
            row.cells[i].text = str(val)
    return t


def bullet(doc, text, level=0):
    p = doc.add_paragraph(text, style="List Bullet")
    p.paragraph_format.left_indent = Inches(0.25 * (level + 1))
    return p


# ── document ───────────────────────────────────────────────────────────────────

doc = Document()

# Title
t = doc.add_heading("AI Project — Technical Overview", 0)
t.alignment = WD_ALIGN_PARAGRAPH.CENTER
doc.add_paragraph(
    f"Last updated: 2026-03-06 | Model: {MODEL} | Runtime: Python 3.11+"
).alignment = WD_ALIGN_PARAGRAPH.CENTER
doc.add_paragraph()

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "1. Project Architecture", 1)
body(doc, (
    f"my_ai is a local-first AI coding assistant that runs entirely on the developer's machine. "
    f"Persistent long-term memory is stored in ChromaDB. The Anthropic API ({MODEL}) is the only "
    f"external dependency requiring a network connection. The agent operates autonomously through "
    f"a native tool-calling loop — it plans, executes tools, and self-corrects without manual "
    f"step-by-step prompting from the user."
))
doc.add_paragraph()
body(doc, "High-level data flow:")
code(doc, """\
User input (main.py)
  │
  ├─ /learn  → ingest.py → Memory.add_document()  → ChromaDB [knowledge]
  ├─ /forget → Memory.knowledge / corrections .delete()
  │
  └─ chat message
       │
       ├─ Memory.search_corrections()        ← highest priority
       ├─ Memory.search_knowledge()
       ├─ Memory.search_conversations()
       │
       ├─ _prune_context()                   ← slot-based token budget
       ├─ _build_memory_context()
       │
       ├─ CodingAgent.run_task()
       │     └─ chat()  →  Anthropic API  (tools=TOOL_SCHEMAS, native tool calling)
       │           └─ _agentic_loop()
       │                 ├─ detect tool_use blocks
       │                 ├─ SecurityManager.call(tool_name, **kwargs)
       │                 ├─ inject tool_result → _continue() → next API call
       │                 ├─ finish_task    → TaskOutcome(reason="done")
       │                 ├─ request_input  → TaskOutcome(reason="needs_input")
       │                 ├─ circuit_breaker→ TaskOutcome(reason="circuit_breaker")
       │                 └─ limit_reached  → TaskOutcome(reason="limit_reached")
       │
       └─ Memory.save_exchange()             ← persisted to ChromaDB + last_exchange.json
""")

table(doc,
    ["Module", "File", "Role"],
    [
        ["Entry point / CLI", "main.py", "Chat loop, slash commands, feedback, handle_learn / handle_forget"],
        ["AI agent", "agent/core.py", "RAG pipeline, autonomous loop, TaskOutcome, API retry, token counter"],
        ["Long-term memory", "agent/memory.py", "ChromaDB wrapper, 3 collections, pending-ID persistence"],
        ["Tool execution", "agent/tools.py", "SecurityManager, Docker sandbox, _ensure_docker_ready, 9 tools"],
        ["Ingestion", "ingest.py", "PDF/URL/text/py/md/json/csv/html → chunks → ChromaDB"],
        ["Configuration", "config.py", "API key, model, RAG hyperparameters, autonomous flags, system prompt"],
        ["Doc generator", "_build_docx.py", "Generates this document from live config values"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "2. Configuration (config.py)", 1)
table(doc,
    ["Constant", "Default", "Role"],
    [
        ["MODEL", MODEL, "Anthropic model ID — imported by all modules that call the API"],
        ["AI_NAME", "DevBot (env)", "Injected into SYSTEM_PROMPT via .format(name=AI_NAME)"],
        ["RAG_TOTAL_BUDGET", "8 000 tokens", "Total token envelope for the RAG memory block"],
        ["RAG_SYSTEM_RESERVE", "500 tokens", "Always held back for SYSTEM_PROMPT; never counted in RAG"],
        ["RAG_MAX_PAST", "5 exchanges", "Hard cap on conversations kept in active context window"],
        ["RAG_FETCH_PAST", "20 exchanges", "Exchanges fetched from ChromaDB before reranking (must > RAG_MAX_PAST)"],
        ["MAX_TOOL_CALLS", "10", "Max _agentic_loop iterations per autonomous run"],
        ["MAX_AUTONOMOUS_STEPS", "15", "Circuit-breaker: max individual tool_use blocks before forced stop"],
        ["AUTO_RUN_DANGEROUS_TOOLS", "True", "When True, run_code and write_file execute without a Y/N prompt"],
    ]
)
body(doc, (
    "Invariant enforced in CodingAgent.__init__: RAG_FETCH_PAST must be strictly greater than "
    "RAG_MAX_PAST. Violation raises ValueError at startup (if/raise, not assert — cannot be "
    "disabled with python -O). This ensures past[RAG_MAX_PAST:] is non-empty so auto-summarisation "
    "always has exchanges to compress."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "3. Long-term Memory (agent/memory.py)", 1)

heading(doc, "3.1 ChromaDB Collections", 2)
table(doc,
    ["Collection", "Priority", "Content", "Utility score"],
    [
        ["corrections", "1 — highest", "User-validated fixes (question + wrong + correct answer)", "N/A"],
        ["conversations", "2", "Past Q&A exchanges (User: … / Assistant: …)", "1 (default) → 5 (boosted)"],
        ["knowledge", "3", "Ingested docs, summaries, validated good answers", "N/A"],
    ]
)

heading(doc, "3.2 Embedding", 2)
body(doc, (
    "Model: all-MiniLM-L6-v2 (384-dim, via chromadb.utils.embedding_functions.DefaultEmbeddingFunction). "
    "Distance metric: L2 (squared). Relation to cosine similarity: squared_L2 = 2 × (1 − cosine_sim). "
    "Near-duplicate threshold: 0.10 → cosine_sim ≥ 0.95."
))

heading(doc, "3.3 Re-ranking (_rerank_by_recency)", 2)
code(doc, """\
final_score = sim_weight    × similarity_score     # 1 / (1 + L2_dist)
            + recency_weight × recency_score        # normalised ISO timestamp
            + utility_weight × utility_score        # (raw_score − 1) / 4

sim_weight = 1 − recency_weight − utility_weight

Collection weights:
  corrections  : recency=0.35, utility=0.00
  conversations: recency=0.25, utility=0.20
  knowledge    : recency=0.15, utility=0.00
""")

heading(doc, "3.4 Pending-Feedback Persistence (crash-safe)", 2)
body(doc, (
    "Problem: _last_exchange_id lives only in RAM. If the process crashes after the AI responds "
    "but before the user gives feedback (Enter / correction), the exchange stays at utility_score=1 "
    "forever — the boost is silently lost."
))
body(doc, "Solution: atomic JSON file data/last_exchange.json.")
code(doc, """\
# Lifecycle of data/last_exchange.json

save_exchange(user_msg, ai_msg)
  → entry_id = uuid4()
  → ChromaDB conversations.add(...)       # durable
  → _save_pending_id(entry_id)            # atomic: write .tmp → os.replace()
  → { "id": "uuid-xyz", "saved_at": "..." }

[CRASH / RESTART]

Memory.__init__()
  → _last_exchange_id = _load_pending_id()   # reads data/last_exchange.json
  → "uuid-xyz"  ← restored ✅

boost_last_exchange()
  → conversations.update(utility_score=5)
  → _clear_pending_id()                   # os.remove(last_exchange.json)
""")
table(doc,
    ["Guarantee", "Mechanism"],
    [
        ["Atomic write", "Write to .tmp then os.replace() — no half-written file"],
        ["Error-safe read", "except (FileNotFoundError, JSONDecodeError, OSError): return ''"],
        ["No double-boost", "File removed immediately after conversations.update() succeeds"],
        ["Orphan ID cleanup", "If ChromaDB has no matching ID → _clear_pending_id() removes stale file"],
    ]
)

heading(doc, "3.5 Auto-Summarisation", 2)
body(doc, (
    "_prune_context fetches up to RAG_FETCH_PAST exchanges from ChromaDB. "
    "The first RAG_MAX_PAST fit in the active context window. "
    "Exchanges beyond that cap (past[RAG_MAX_PAST:]) are compressed by "
    "summarize_old_exchange() and stored in the knowledge collection (source='summary') "
    "so they remain semantically searchable in future sessions."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "4. RAG Pipeline (agent/core.py)", 1)

heading(doc, "4.1 Slot-based Token Budget", 2)
table(doc,
    ["Priority", "Slot", "Budget", "Policy"],
    [
        ["1", "System prompt", "500 tok (RAG_SYSTEM_RESERVE)", "Always reserved — never counted in RAG block"],
        ["2", "Corrections", "Remainder", "All corrections kept — never dropped"],
        ["3", "Past exchanges", "≤ RAG_MAX_PAST (5)", "Newest first; oldest pruned first"],
        ["4", "Knowledge chunks", "Remainder", "Highest-relevance chunks fill leftover budget"],
    ]
)

heading(doc, "4.2 Token Counting (_count_tokens)", 2)
body(doc, "Primary path: tiktoken cl100k_base (lazy-loaded). Accurate to ±2% for Claude models.")
body(doc, "Fallback (tiktoken absent):")
code(doc, """\
# Conservative fallback — Python code averages ~3.2 chars/token.
# Using // 3 slightly over-estimates (+6.6%) which makes the pruner
# conservative rather than permissive (// 4 under-estimates by ~20%
# and can cause HTTP 400 context-overflow errors from the API).
return max(1, len(text) // 3)
""")

heading(doc, "4.3 API Retry (_call_with_retry)", 2)
table(doc,
    ["Error type", "Action", "Max attempts"],
    [
        ["RateLimitError (429)", "Retry with exponential backoff (1 s, 2 s, 4 s)", "4 total"],
        ["InternalServerError (5xx)", "Retry", "4 total"],
        ["APIConnectionError", "Retry", "4 total"],
        ["AuthenticationError", "Raise immediately", "1"],
        ["BadRequestError", "Raise immediately", "1"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "5. Native Tool-Calling API", 1)
body(doc, (
    "The agent uses the Anthropic native tool-calling API exclusively. Tool definitions are "
    "declared in TOOL_SCHEMAS (a list[dict] in agent/tools.py) and passed as tools=TOOL_SCHEMAS "
    "to every client.messages.create() call. The model emits tool_use content blocks (not text) "
    "when it decides to invoke a tool; the agent reads block.name and block.input, dispatches "
    "through SecurityManager.call(), and injects the result as a tool_result content block. "
    "No regex parsing of AI text is involved."
))
code(doc, """\
# Simplified native tool-call cycle (one iteration of _agentic_loop)

response = client.messages.create(
    model=MODEL,
    tools=TOOL_SCHEMAS,          # declares all 9 tool schemas to the API
    messages=history,
    ...
)

for block in response.content:
    if block.type == "tool_use":
        result = security.call(block.name, **block.input)
        history.append({
            "role": "user",
            "content": [{
                "type":        "tool_result",
                "tool_use_id": block.id,
                "content":     json.dumps(result),
                "is_error":    not result.get("success", True),
            }]
        })
""")

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "6. Autonomous Event Loop (agent/core.py)", 1)

heading(doc, "6.1 TaskOutcome Dataclass", 2)
body(doc, (
    "run_task() and continue_with() both return a TaskOutcome. main.py branches on reason "
    "to decide what to show the user and whether to collect more input."
))
code(doc, """\
@dataclass
class TaskOutcome:
    response: str          # text to display to the user
    reason:   str          # one of the four values below
    question: str = ""     # populated only when reason == "needs_input"

# reason values:
# "done"            finish_task was called, or response had no tool calls.
# "needs_input"     request_input was called mid-task.
#                   call agent.continue_with(user_reply) to resume.
# "limit_reached"   MAX_TOOL_CALLS iterations exhausted.
# "circuit_breaker" MAX_AUTONOMOUS_STEPS individual tool_use blocks fired
#                   without finish_task or request_input. History is cleared.
""")

heading(doc, "6.2 run_task() — entry point for a new task", 2)
code(doc, """\
def run_task(user_message, on_tool_result=None) -> TaskOutcome:
    self._pending_tool_outputs = []   # clear stale state from previous task
    self._autonomous_steps     = 0    # reset circuit-breaker budget
    response = self.chat(user_message)   # RAG-enriched API call
    return self._agentic_loop(response, on_tool_result)
""")

heading(doc, "6.3 continue_with() — resume after request_input", 2)
code(doc, """\
def continue_with(user_reply, on_tool_result=None) -> TaskOutcome:
    # Combine buffered tool_results with the human reply in ONE user turn
    # (keeps history user/assistant alternation valid).
    combined = self._pending_tool_outputs + [
        {"type": "text", "text": f"Human reply: {user_reply}"}
    ]
    self._pending_tool_outputs = []
    self._autonomous_steps     = 0   # human intervened → reset consecutive count
    self.history.append({"role": "user", "content": combined})
    response = self._continue()
    return self._agentic_loop(response, on_tool_result)
""")

heading(doc, "6.4 _agentic_loop() — core iteration engine", 2)
body(doc, (
    "_agentic_loop() is the shared engine called by both run_task() and continue_with(). "
    "It runs until one of four stop conditions fires:"
))
code(doc, """\
for iteration in range(1, MAX_TOOL_CALLS + 1):

    if response.stop_reason != "tool_use":
        return TaskOutcome(reason="done")        # ← model finished voluntarily

    tool_use_blocks = [b for b in response.content if b.type == "tool_use"]

    # Circuit breaker — checked BEFORE executing tools
    self._autonomous_steps += len(tool_use_blocks)
    if self._autonomous_steps > MAX_AUTONOMOUS_STEPS:
        return TaskOutcome(reason="circuit_breaker")  # ← runaway agent stopped

    for block in tool_use_blocks:
        result = security.call(block.name, **block.input)
        on_tool_result(block.name, result)       # render panel in main.py

        if result.get("done"):
            finish_summary = result["summary"]   # ← finish_task called
        elif result.get("needs_input"):
            input_question = result["question"]  # ← request_input called

    if input_question:
        self._pending_tool_outputs = tool_results
        return TaskOutcome(reason="needs_input", question=input_question)

    history.append({"role": "user", "content": tool_results})

    if finish_summary:
        return TaskOutcome(response=finish_summary, reason="done")

    if iteration == MAX_TOOL_CALLS:
        return TaskOutcome(reason="limit_reached")  # ← iteration cap hit

    response = self._continue()                  # next API call, no RAG
""")

heading(doc, "6.5 Circuit Breaker", 2)
body(doc, (
    "_autonomous_steps counts individual tool_use blocks (not loop iterations), so a single "
    "response containing 3 parallel tool calls consumes 3 units of budget. The counter resets "
    "at the start of run_task() (new task) and at the start of continue_with() (human intervened). "
    "When the limit fires, main.py prints a Circuit Breaker panel, calls agent.reset() to clear "
    "short-term history, and waits for fresh input."
))
table(doc,
    ["Config constant", "Value", "Meaning"],
    [
        ["MAX_AUTONOMOUS_STEPS", "15", "Max total tool_use blocks per autonomous run"],
        ["MAX_TOOL_CALLS", "10", "Max _agentic_loop iterations per run"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "7. Planning Protocol", 1)
body(doc, (
    "The system prompt mandates a two-block planning protocol on every response. "
    "The plan is then persisted via update_plan() so it survives multi-step agentic loops "
    "and even process crashes (stored atomically in data/active_plan.json)."
))
code(doc, """\
<thinking>
Private scratchpad: reason about what the task requires, what risks or edge
cases exist, and which approach to take. Free-form; never shown to the user.
</thinking>

<plan>
Task: <one-line description of the overall goal>
[x] 1/N Completed sub-task
[ ] 2/N Current sub-task   ← step about to execute
[ ] 3/N Future sub-task
</plan>
""")
body(doc, "After outputting the <plan> block, the model immediately calls update_plan(content=<plan text>).")
body(doc, "The persisted plan is re-injected into the system prompt via _build_system_prompt() on every loop iteration:")
code(doc, """\
def _build_system_prompt(self) -> str:
    plan = get_current_plan()
    if not plan:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT + f"\\n\\n## Active task plan\\n{plan}"
""")
table(doc,
    ["Plan lifecycle event", "Action"],
    [
        ["Agent outputs <plan>", "Immediately calls update_plan() — persists to data/active_plan.json"],
        ["Each _continue() call", "_build_system_prompt() re-injects the plan into system prompt"],
        ["finish_task() called", "reset_plan() clears memory and removes data/active_plan.json"],
        ["CodingAgent.__init__", "load_plan() restores any plan that survived a crash"],
        ["agent.reset()", "reset_plan() called — short-term history and plan both cleared"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "8. Tool Execution (agent/tools.py)", 1)

heading(doc, "8.1 SecurityManager — 4-gate pipeline", 2)
code(doc, """\
SecurityManager.call(tool_name, **kwargs)
  Gate 1 → Is tool_name in _registry?           unknown tools rejected immediately
  Gate 2 → Path args sandboxed via _safe_path()  os.realpath + PROJECT_ROOT prefix check
  Gate 3 → Is tool in DANGEROUS set?
             AUTO_RUN_DANGEROUS_TOOLS=True  → log audit line, execute autonomously
             AUTO_RUN_DANGEROUS_TOOLS=False → y/N prompt; abort if denied
  Gate 4 → Execute tool function; return result dict
""")
body(doc, (
    "AUTO_RUN_DANGEROUS_TOOLS (config.py, default True) controls whether DANGEROUS tools "
    "require explicit human approval. Even with auto-run enabled, all tool calls are "
    "logged with an audit line showing the tool name, parameters, and a unified diff "
    "(for write_file) before execution."
))

heading(doc, "8.2 Docker Readiness (_ensure_docker_ready)", 2)
body(doc, (
    "_ensure_docker_ready() runs once at module import time (module-level call at the bottom "
    "of the Readers section). It sets the module-level flag _DOCKER_AVAILABLE. run_code() "
    "checks this flag before attempting any Docker subprocess — it returns a clear error "
    "message if Docker is unavailable rather than crashing with a cryptic FileNotFoundError."
))
code(doc, """\
_DOCKER_IMAGE     = "python:3.11-alpine"
_DOCKER_AVAILABLE = False    # set True only by _ensure_docker_ready()

def _ensure_docker_ready():
    # Step 1 — verify daemon is reachable
    result = subprocess.run(["docker", "info"], capture_output=True, timeout=10)
    if result.returncode != 0:
        print("[tools] WARNING: Docker daemon not running. run_code disabled.", stderr)
        return
    # Step 2 — check image exists locally
    inspect = subprocess.run(["docker", "image", "inspect", _DOCKER_IMAGE], ...)
    if inspect.returncode != 0:
        # Step 3 — pull automatically (300 s timeout for first pull)
        pull = subprocess.run(["docker", "pull", _DOCKER_IMAGE], timeout=300)
        if pull.returncode != 0:
            print("[tools] WARNING: Pull failed. run_code disabled.", stderr)
            return
    _DOCKER_AVAILABLE = True

_ensure_docker_ready()   # ← called at import time
""")
table(doc,
    ["Failure mode", "Warning printed", "Result"],
    [
        ["docker not on PATH", "Docker is not installed (or not on PATH)", "_DOCKER_AVAILABLE stays False"],
        ["Daemon not running", "Docker daemon is not running", "_DOCKER_AVAILABLE stays False"],
        ["docker info timeout", "'docker info' timed out", "_DOCKER_AVAILABLE stays False"],
        ["Image missing, pull OK", "Pulling… / pulled successfully", "_DOCKER_AVAILABLE = True"],
        ["Pull fails / times out", "Failed to pull / pull timed out", "_DOCKER_AVAILABLE stays False"],
    ]
)

heading(doc, "8.3 Docker Sandbox (run_code)", 2)
body(doc, "run_code() executes Python snippets inside an ephemeral, isolated container.")
table(doc,
    ["Parameter", "Value", "Purpose"],
    [
        ["Image", "python:3.11-alpine", "Minimal Python runtime; pulled automatically if absent"],
        ["--rm", "always", "Container auto-removed after execution"],
        ["--network", "none", "No outbound or inbound network access"],
        ["--pids-limit", "64", "Fork-bomb prevention"],
        ["--security-opt", "no-new-privileges", "Blocks privilege escalation inside container"],
        ["Timeout", "10 s (wall-clock)", "subprocess.run timeout; container killed via docker kill on expiry"],
        ["Mounts", "none", "Container sees no host filesystem"],
        ["Code delivery", "python -c <code> (list form)", "No shell=True; no shell injection possible"],
    ]
)
code(doc, """\
def run_code(code, language="python") -> dict:
    if not _DOCKER_AVAILABLE:
        return {"success": False, "output": "Docker is not available. run_code() is disabled."}
    container_name = f"agent-sandbox-{uuid.uuid4().hex[:12]}"
    try:
        result = subprocess.run(
            ["docker", "run", "--rm",
             "--name", container_name, "--network=none",
             "--pids-limit", "64", "--security-opt", "no-new-privileges",
             _DOCKER_IMAGE, "python", "-c", code],
            capture_output=True, text=True, timeout=10,
        )
        ...
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", container_name], capture_output=True)
        return {"success": False, "output": "Execution timed out (10 s). Container killed."}
""")

heading(doc, "8.4 Tool Inventory (9 tools)", 2)
table(doc,
    ["Tool", "Class", "Path-sandboxed", "Description"],
    [
        ["scan_project_structure()", "SAFE", "No", "Recursive directory tree of my_ai/ — always call before guessing paths"],
        ["list_files(directory)", "SAFE", "Yes", "Contents of one directory within the project sandbox"],
        ["read_file(path)", "SAFE", "Yes", "Full text of a file, sandboxed to PROJECT_ROOT"],
        ["lint_code(code)", "SAFE", "No", "flake8 → pylint cascade; returns errors + has_errors flag"],
        ["run_code(code)", "DANGEROUS", "No", "Execute Python in Docker sandbox; requires _DOCKER_AVAILABLE=True"],
        ["write_file(path, content)", "DANGEROUS", "Yes", "Write file; auto-.bak backup before any overwrite"],
        ["request_input(question)", "SAFE", "No", "Pause loop; ask human for clarification; resume via continue_with()"],
        ["finish_task(summary)", "SAFE", "No", "Signal task complete; clear plan; return summary as final response"],
        ["update_plan(content)", "SAFE", "No", "Persist agent's <plan> text to data/active_plan.json atomically"],
    ]
)
body(doc, (
    "DANGEROUS tools (run_code, write_file) are gated by AUTO_RUN_DANGEROUS_TOOLS. "
    "When True (default), they execute autonomously with an audit log line. "
    "When False, they require a human y/N confirmation via stdin."
))

heading(doc, "8.5 Source-File Protection in write_file", 2)
body(doc, (
    "_PROTECTED_FILES frozenset contains 6 core source files (absolute realpaths, normalised "
    "for case-insensitive comparison on Windows). Any existing file — protected or not — "
    "always receives a .bak backup before overwrite (written atomically via .bak.tmp → os.replace()). "
    "This ensures config.py, core.py, memory.py, tools.py, main.py, and ingest.py can always "
    "be recovered after an erroneous AI-generated write."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "9. Main Loop (main.py)", 1)

heading(doc, "9.1 Event-loop State Machine", 2)
body(doc, (
    "main.py maintains two state variables — pending_input and is_continuation — that "
    "control whether the next user prompt starts a fresh task or resumes a paused one."
))
code(doc, """\
pending_input   : str | None   # text to feed on the next iteration; None = block for input
is_continuation : bool         # True while mid-task after a request_input pause

loop:
  if pending_input is None → Prompt.ask()  (blocks for user input)

  if not is_continuation:
    handle slash commands (exit / reset / stats / /learn / /forget)

  if is_continuation:
    outcome = agent.continue_with(pending_input, on_tool_result=...)
  else:
    outcome = agent.run_task(pending_input, on_tool_result=...)

  match outcome.reason:
    "needs_input"     → show question panel; is_continuation = True; loop
    "circuit_breaker" → show error panel; agent.reset(); is_continuation = False; loop
    "done" / "limit_reached" → show response; ask_feedback(); loop
""")

heading(doc, "9.2 Slash Commands", 2)
table(doc,
    ["Command", "Handler", "Action"],
    [
        ["/learn <file|folder|url>", "handle_learn()", "Ingest file(s) or URL into knowledge collection without leaving chat"],
        ["/forget <keyword>", "handle_forget()", "Semantic search → preview matches → confirm → delete from ChromaDB"],
        ["reset", "agent.reset()", "Clear short-term history and active plan (long-term memory kept)"],
        ["stats", "agent.memory_stats()", "Print ChromaDB collection counts"],
        ["exit", "break", "Quit the application"],
    ]
)

heading(doc, "9.3 Feedback Loop", 2)
body(doc, (
    "After every completed task (reason 'done' or 'limit_reached'), main.py calls ask_feedback(). "
    "The user can press Enter (correct — calls learn_positive()), type 'n' (wrong — next input "
    "becomes the correction), or type a correction directly (calls learn_correction(text)). "
    "learn_positive() calls boost_last_exchange() which raises the conversation's utility_score "
    "to 5 so it outranks casual chatter in future RAG retrieval."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "10. Ingestion Pipeline (ingest.py)", 1)
table(doc,
    ["Extension", "Reader function", "Strategy"],
    [
        [".txt", "read_txt()", "Direct UTF-8 read"],
        [".pdf", "read_pdf()", "pypdf PdfReader — page-by-page text extraction"],
        [".py", "read_py()", "Alias for read_txt — source treated as plain text"],
        [".md", "read_md()", "Alias for read_txt — Markdown treated as plain text"],
        [".json", "read_json()", "Alias for read_txt — JSON treated as plain text"],
        [".csv", "read_csv()", "csv.DictReader — each row formatted as 'col: val | col: val'"],
        [".html", "read_html()", "BeautifulSoup — strips script/style/nav/footer; extracts clean text"],
        ["URL", "read_url()", "requests + BeautifulSoup (same BS4 logic as read_html); returns (text, title)"],
    ]
)
body(doc, (
    "Supported extensions are declared in the module-level tuple _SUPPORTED_EXTS "
    "(.txt, .pdf, .py, .md, .json, .csv, .html). Both the ingest.py main() folder scanner "
    "and main.py's handle_learn() folder scanner reference this same tuple so the lists "
    "never diverge."
))
body(doc, (
    "Chunk deduplication: near-duplicate detection via vector similarity "
    "(cosine_sim ≥ 0.95 → squared_L2 < 0.10). When a near-duplicate is found, the existing "
    "chunk's timestamp is refreshed (update_chunk_timestamp) instead of inserting a duplicate. "
    "Chunks: 500 words, 100-word overlap."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "11. Key Invariants and Safety Rules", 1)
table(doc,
    ["Invariant", "Where enforced", "Consequence if violated"],
    [
        ["RAG_FETCH_PAST > RAG_MAX_PAST",
         "CodingAgent.__init__ (if/raise ValueError)",
         "past[RAG_MAX_PAST:] always empty → summarise_old_exchange() never called → long-term compression silently stops"],
        ["_count_tokens fallback ≥ actual token count",
         "_count_tokens: // 3 (over-estimate)",
         "Under-estimate causes _prune_context to allow too much context → API HTTP 400"],
        ["_DOCKER_AVAILABLE gate in run_code",
         "module import (_ensure_docker_ready)",
         "Without the gate: FileNotFoundError crashes the agent mid-task"],
        ["All file writes sandboxed to PROJECT_ROOT",
         "_safe_path() in SecurityManager gate 2",
         "AI could overwrite arbitrary filesystem paths"],
        ["Source files always backed up before overwrite",
         "_PROTECTED_FILES + .bak in write_file",
         "Erroneous AI code could permanently corrupt config.py / core.py"],
        ["Atomic writes for all critical state",
         "os.replace() in _save_pending_id, write_file, update_plan",
         "Half-written files on crash → corrupt state"],
        ["finish_task wins over request_input in same batch",
         "_agentic_loop: finish_summary checked first",
         "request_input could interrupt a task that has already completed"],
        ["Circuit breaker resets on human intervention",
         "run_task() and continue_with() both set _autonomous_steps=0",
         "Budget not reset → every request_input reply immediately triggers circuit_breaker"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "12. Friction Points and Future Improvements", 1)
table(doc,
    ["Area", "Current limitation", "Suggested improvement"],
    [
        ["Token counting",
         "tiktoken fallback (// 3) is still approximate",
         "Use client.beta.messages.count_tokens() (Anthropic beta API) for exact counts"],
        ["Feedback window",
         "pending-ID file survives indefinitely if user never gives feedback",
         "Add saved_at expiry check: ignore IDs older than 24 h"],
        ["Docker cold-start",
         "_ensure_docker_ready() blocks at import time; slow first run on network-constrained machines",
         "Run the readiness check in a background thread; disable run_code until the thread completes"],
        ["ChromaDB scaling",
         "All queries fetch up to 20 results regardless of collection size",
         "Make fetch count proportional to collection size (min 10, max 50)"],
        ["Parallel tool calls",
         "Circuit breaker counts parallel tool_use blocks equally, which is correct but can feel aggressive",
         "Expose a separate MAX_PARALLEL_TOOLS limit so single-step fan-outs don't consume the full budget"],
        ["plan persistence",
         "data/active_plan.json is plain JSON — no schema validation",
         "Add a version field and schema check in load_plan() to handle future plan format changes"],
    ]
)

# Save
doc.save(OUT)
print(f"Saved: {OUT}")
print(f"  Paragraphs : {len(doc.paragraphs)}")
print(f"  Tables     : {len(doc.tables)}")
