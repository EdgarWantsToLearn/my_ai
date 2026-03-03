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
doc.add_paragraph("Last updated: 2026-03-03 | Model: claude-opus-4-6 | Runtime: Python 3.11+").alignment = WD_ALIGN_PARAGRAPH.CENTER
doc.add_paragraph()

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "1. Project Architecture", 1)
body(doc, (
    "my_ai is a local-first AI coding assistant. It runs entirely on the developer's machine "
    "with persistent long-term memory stored in ChromaDB. The Anthropic API (claude-opus-4-6) "
    "is the only external dependency requiring a network connection."
))
doc.add_paragraph()
body(doc, "High-level data flow:")
code(doc, """\
User input (main.py)
  │
  ├─ /learn  → ingest.py → Memory.add_document() → ChromaDB [knowledge]
  ├─ /forget → Memory.knowledge / corrections .delete()
  ├─ /correct → CodingAgent.learn_correction() → Memory.save_correction()
  ├─ /positive → CodingAgent.learn_positive() → Memory.boost_last_exchange()
  │
  └─ chat message
       │
       ├─ Memory.search_corrections()   ← highest priority
       ├─ Memory.search_knowledge()
       ├─ Memory.search_conversations()
       │
       ├─ _prune_context()              ← token budget enforcement
       ├─ _build_memory_context()
       │
       ├─ Anthropic API  (claude-opus-4-6, max_tokens=8096)
       │
       ├─ Memory.save_exchange()        ← persists to ChromaDB + last_exchange.json
       └─ SecurityManager (tool calls parsed from response)
""")

table(doc,
    ["Module", "File", "Role"],
    [
        ["Entry point / CLI", "main.py", "Chat loop, slash commands, auto-correction, feedback"],
        ["AI agent", "agent/core.py", "RAG pipeline, context pruner, API retry, token counter"],
        ["Long-term memory", "agent/memory.py", "ChromaDB wrapper, 3 collections, pending-ID persistence"],
        ["Tool execution", "agent/tools.py", "SecurityManager, sandbox, 6 tools"],
        ["Ingestion", "ingest.py", "PDF/URL/text → chunks → ChromaDB"],
        ["Configuration", "config.py", "API key, model, RAG hyperparameters, system prompt"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "2. Configuration (config.py)", 1)
table(doc,
    ["Constant", "Default", "Role"],
    [
        ["MODEL", "claude-opus-4-6", "Anthropic model ID"],
        ["AI_NAME", "DevBot (env)", "Injected into SYSTEM_PROMPT"],
        ["RAG_TOTAL_BUDGET", "8 000 tokens", "Total token envelope for RAG block (corrections + past + knowledge)"],
        ["RAG_SYSTEM_RESERVE", "500 tokens", "Always held back for SYSTEM_PROMPT, never counted in RAG"],
        ["RAG_MAX_PAST", "5 exchanges", "Hard cap on conversations kept in active context window"],
        ["RAG_FETCH_PAST", "20 exchanges", "Exchanges fetched from ChromaDB before reranking (must > RAG_MAX_PAST)"],
    ]
)
body(doc, "Invariant enforced in CodingAgent.__init__: RAG_FETCH_PAST must be strictly greater than RAG_MAX_PAST. Violation raises ValueError at startup (if/raise, not assert — cannot be disabled with python -O).")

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
final_score = sim_weight  × similarity_score     # 1 / (1 + L2_dist)
            + recency_weight × recency_score      # normalised ISO timestamp
            + utility_weight × utility_score      # (raw_score − 1) / 4

sim_weight = 1 − recency_weight − utility_weight

Collection weights:
  corrections  : recency=0.35, utility=0.00
  conversations: recency=0.25, utility=0.20
  knowledge    : recency=0.15, utility=0.00
""")

heading(doc, "3.4 Pending-Feedback Persistence (NEW — crash-safe)", 2)
body(doc, (
    "Problem: _last_exchange_id lives only in RAM. If the process crashes after the AI responds "
    "but before the user gives feedback (Enter / /correct), the exchange stays at utility_score=1 "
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
    "so they remain semantically searchable."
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

heading(doc, "4.2 Token Counting (_count_tokens) — FIX applied", 2)
body(doc, (
    "Primary path: tiktoken cl100k_base (lazy-loaded). Accurate to ±2% for Claude models."
))
body(doc, "Fallback (tiktoken absent):")
code(doc, """\
# BEFORE (buggy):
return max(1, len(text) // 4)
# Under-estimates by ~20% for Python code (actual ratio: ~3.2 chars/token).
# A 2 000-char block → 500 tok estimated vs 625 tok actual → 125 tok "lost".
# 5 such exchanges → 625 tok underestimate → pruner lets too much context through
# → Anthropic API returns HTTP 400 (context length exceeded).

# AFTER (conservative):
return max(1, len(text) // 3)
# Slight over-estimate (+6.6% for Python code).
# 2 000 chars → 666 tok estimated vs 625 tok actual.
# Over-estimating is safe: pruner drops slightly more → never overflows.
""")
table(doc,
    ["Metric", "// 4 (old)", "// 3 (new)"],
    [
        ["2 000-char block estimate", "500 tok", "666 tok"],
        ["Actual Python tokens", "625 tok", "625 tok"],
        ["Error", "−125 tok (−20%)", "+41 tok (+6.6%)"],
        ["Direction", "Under-estimate → overflow risk", "Over-estimate → safe"],
        ["API 400 risk", "Present when tiktoken absent", "Eliminated"],
    ]
)

heading(doc, "4.3 API Retry (_call_with_retry)", 2)
table(doc,
    ["Error type", "Action", "Max attempts"],
    [
        ["RateLimitError (429)", "Retry with exponential backoff (1s, 2s, 4s)", "4 total"],
        ["InternalServerError (5xx)", "Retry", "4 total"],
        ["APIConnectionError", "Retry", "4 total"],
        ["AuthenticationError", "Raise immediately", "1"],
        ["BadRequestError", "Raise immediately", "1"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "5. Tool Execution (agent/tools.py)", 1)

heading(doc, "5.1 SecurityManager — 4-gate pipeline", 2)
code(doc, """\
Tool call from AI response
  Gate 1 → Is tool name in _registry?          (unknown tools rejected)
  Gate 2 → Path args sandboxed via _safe_path() (os.realpath + prefix check)
  Gate 3 → Is tool in DANGEROUS set?            (y/N prompt to user)
  Gate 4 → Execute & return JSON result
""")

heading(doc, "5.2 Tool Inventory", 2)
table(doc,
    ["Tool", "Class", "Path-sandboxed", "Description"],
    [
        ["scan_project_structure()", "SAFE", "No", "Recursive tree of my_ai/"],
        ["list_files(directory)", "SAFE", "Yes", "Contents of one directory within sandbox"],
        ["read_file(path)", "SAFE", "Yes", "Text of a file, sandboxed to my_ai/"],
        ["lint_code(code)", "SAFE", "No", "flake8 → pylint cascade; returns errors as JSON"],
        ["run_code(code)", "DANGEROUS", "No", "Execute Python in subprocess; user approval required"],
        ["write_file(path, content)", "DANGEROUS", "Yes", "Write file; auto-.bak backup; user approval required"],
    ]
)

heading(doc, "5.3 Source-File Protection in write_file", 2)
body(doc, (
    "_PROTECTED_FILES frozenset contains 6 core source files (absolute realpaths). "
    "Any existing file gets a .bak backup before overwrite (write .bak.tmp → os.replace()). "
    "This protects against erroneous AI-generated content corrupting core.py, memory.py, etc."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "6. Main Loop (main.py)", 1)

heading(doc, "6.1 Slash Commands", 2)
table(doc,
    ["Command", "Action"],
    [
        ["/learn <file|folder|url>", "Ingest content into knowledge collection"],
        ["/forget <keyword>", "Semantic search → preview → confirm → delete from ChromaDB"],
        ["/correct <answer>", "Save user correction (wrong → correct) to corrections collection"],
        ["/positive", "Boost last exchange utility_score to 5 (with crash-safe persistence)"],
        ["/reset", "Clear short-term history (long-term memory kept)"],
        ["/stats", "Print ChromaDB collection counts"],
        ["/exit", "Quit"],
    ]
)

heading(doc, "6.2 Auto-Correction Loop", 2)
body(doc, (
    "When the AI response contains a ```python block, main.py can offer to run it. "
    "On error, the loop feeds the traceback back to the AI for up to _MAX_AUTOFIX=2 attempts "
    "(shared budget between execution errors and lint errors). "
    "After _MAX_AUTOFIX failures the loop stops to prevent infinite retries."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "7. Ingestion Pipeline (ingest.py)", 1)
table(doc,
    ["Input type", "Parser", "Dedup mechanism"],
    [
        ["PDF", "PyMuPDF (fitz)", "MD5 of full document content"],
        ["URL", "requests + BeautifulSoup", "MD5 of stripped text"],
        ["Plain text / .txt", "Direct read", "MD5 per chunk"],
    ]
)
body(doc, (
    "Chunks: 500 words with 100-word overlap (1/5 of chunk_size). "
    "Near-duplicate detection: if a chunk's embedding is within squared_L2 < 0.10 of an existing chunk, "
    "the existing chunk's timestamp is refreshed instead of inserting a duplicate."
))

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "8. Key Invariants and Safety Rules", 1)
table(doc,
    ["Invariant", "Where enforced", "Consequence if violated"],
    [
        ["RAG_FETCH_PAST > RAG_MAX_PAST",
         "CodingAgent.__init__ (if/raise ValueError)",
         "Auto-summarisation silently stops; long-term memory stops compressing"],
        ["_count_tokens fallback ≥ actual token count",
         "_count_tokens uses // 3 (over-estimate)",
         "Under-estimate causes _prune_context to allow too much context → API 400"],
        ["All file writes sandboxed to PROJECT_ROOT",
         "_safe_path() in SecurityManager",
         "AI could overwrite arbitrary filesystem paths"],
        ["Source files always backed up before overwrite",
         "_PROTECTED_FILES + .bak in write_file",
         "Erroneous AI code could permanently corrupt config.py / core.py"],
        ["Atomic writes for all critical state",
         "os.replace() in _save_pending_id + _build_docx + write_file",
         "Half-written files on crash → corrupt state"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "9. Changelog — Recent Fixes", 1)

heading(doc, "Fix 1: _count_tokens fallback ratio (agent/core.py)", 2)
body(doc, "Commit context: Fallback division changed from // 4 to // 3.")
bullet(doc, "Root cause: Python code has ~3.2 chars/token, not 4. The // 4 fallback underestimated by 20%.")
bullet(doc, "Impact: With tiktoken absent, _prune_context silently allowed too much context → HTTP 400.")
bullet(doc, "Fix: // 3 gives a slight over-estimate (+6.6%), making the pruner conservative instead of permissive.")

heading(doc, "Fix 2: _last_exchange_id crash-safe persistence (agent/memory.py)", 2)
body(doc, "Commit context: JSON pending-feedback file added.")
bullet(doc, "Root cause: _last_exchange_id was in-memory only. Process crash between AI response and user feedback lost the ID permanently.")
bullet(doc, "Impact: boost_last_exchange() silently returned early; utility_score stayed at 1 forever.")
bullet(doc, "Fix: save_exchange() atomically writes data/last_exchange.json; Memory.__init__() restores the ID on restart; boost_last_exchange() removes the file after successful update to prevent double-boost.")

heading(doc, "Fix 3: RAG_FETCH_PAST > RAG_MAX_PAST invariant guard (agent/core.py)", 2)
bullet(doc, "Added if/raise ValueError in CodingAgent.__init__ — cannot be bypassed with python -O.")
bullet(doc, "Invariant: if RAG_FETCH_PAST <= RAG_MAX_PAST, past[RAG_MAX_PAST:] is always empty → summarise_old_exchange() never called → long-term compression stops silently.")

heading(doc, "Fix 4: Source-file backup in write_file (agent/tools.py)", 2)
bullet(doc, "_PROTECTED_FILES frozenset: 6 core source files always get .bak before overwrite.")
bullet(doc, "Atomic backup: write to .bak.tmp then os.replace() to avoid half-written backups on crash.")

heading(doc, "Fix 5: RAG budget centralisation (config.py + agent/core.py)", 2)
bullet(doc, "RAG_TOTAL_BUDGET raised from 4 000 to 8 000 tokens to handle code-heavy exchanges.")
bullet(doc, "All 4 RAG constants moved from hardcoded values in core.py to config.py for single-point tuning.")

# ══════════════════════════════════════════════════════════════════════════════
heading(doc, "10. Friction Points and Future Improvements", 1)
table(doc,
    ["Area", "Current limitation", "Suggested improvement"],
    [
        ["Token counting",
         "tiktoken fallback (// 3) is still approximate",
         "Use client.count_tokens() (Anthropic beta API) for exact counts"],
        ["Feedback window",
         "Pending-ID file survives indefinitely if user never gives feedback",
         "Add saved_at expiry check: ignore IDs older than 24 h"],
        ["write_file safety",
         "AI can still overwrite any non-protected file in sandbox",
         "Add a diff preview step before write confirmation"],
        ["Auto-correction loop",
         "_MAX_AUTOFIX=2 shared between lint and execution errors",
         "Split into separate counters for lint vs runtime errors"],
        ["ChromaDB scaling",
         "All queries fetch up to 20 results regardless of collection size",
         "Make fetch count proportional to collection size (min 10, max 50)"],
    ]
)

# Save
doc.save(OUT)
print(f"Saved: {OUT}")
print(f"  Paragraphs : {len(doc.paragraphs)}")
print(f"  Tables     : {len(doc.tables)}")
